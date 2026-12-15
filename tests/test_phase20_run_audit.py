"""Tests for the Phase 20 run audit tool.

The tool decides which Production articles belong to which `cron.yml` run. A wrong
decision silently changes every number in the report, so these tests fix the rules:
a timestamp inside one closed run is that run's; a timestamp inside two runs is
ambiguous and belongs to neither; a timestamp inside a run that is still going is
not a final count; a queued run owns no time at all.

No database and no network is used here. Only the pure functions are tested.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from scripts import phase20_run_audit as audit

BASE = datetime(2026, 12, 11, 6, 0, tzinfo=UTC)


def utc(hour: int, minute: int = 0, second: int = 0) -> datetime:
    return BASE.replace(hour=hour, minute=minute, second=second)


def make_run(
    run_id: int,
    start: datetime | None,
    end: datetime | None,
    status: str = "completed",
    sha: str = "",
    event: str = "workflow_dispatch",
) -> dict:
    return {
        "id": run_id,
        "run_started_at": start.isoformat().replace("+00:00", "Z") if start else None,
        "created_at": (start or BASE).isoformat().replace("+00:00", "Z"),
        "updated_at": end.isoformat().replace("+00:00", "Z") if end else None,
        "status": status,
        "conclusion": "success" if status == "completed" else None,
        "head_sha": sha,
        "head_branch": "main",
        "event": event,
        "run_attempt": 1,
        "html_url": f"https://example.invalid/{run_id}",
    }


def make_row(
    row_id: int,
    at: datetime,
    status: str = "summarized",
    attempt_count: int = 1,
    payload: bool = True,
    summary: bool = True,
    reason: str = "publishable",
) -> audit.ArticleRow:
    return audit.ArticleRow(
        id=row_id,
        at=at,
        status=status,
        attempt_count=attempt_count,
        has_payload=payload,
        has_summary=summary,
        suppressed=False,
        has_p4_key=True,
        reason=reason,
    )


def windows_for(*runs: dict) -> list[audit.RunWindow]:
    return audit.build_windows(list(runs))


class TestAttribute:
    def test_row_inside_one_run_is_assigned(self) -> None:
        windows = windows_for(make_run(1, utc(6), utc(6, 10)))
        kind, owners = audit.attribute(utc(6, 5), windows)
        assert kind == "assigned"
        assert owners == (1,)

    def test_row_inside_two_runs_is_ambiguous(self) -> None:
        windows = windows_for(
            make_run(1, utc(6), utc(6, 30)),
            make_run(2, utc(6, 20), utc(6, 40)),
        )
        kind, owners = audit.attribute(utc(6, 25), windows)
        assert kind == "ambiguous"
        assert set(owners) == {1, 2}

    def test_row_after_a_long_run_is_not_given_to_the_next_run(self) -> None:
        windows = windows_for(
            make_run(1, utc(6), utc(6, 12)),
            make_run(2, utc(7), utc(7, 10)),
        )
        kind, owners = audit.attribute(utc(6, 30), windows)
        assert kind == "unattributed"
        assert owners == ()

    def test_row_inside_a_running_run_is_in_progress(self) -> None:
        windows = windows_for(make_run(1, utc(6), None, status="in_progress"))
        kind, owners = audit.attribute(utc(6, 20), windows)
        assert kind == "in_progress"
        assert owners == (1,)

    def test_queued_run_owns_no_time(self) -> None:
        windows = windows_for(make_run(1, utc(6), None, status="queued"))
        assert windows[0].state == "not_started"
        assert windows[0].claims_time is False
        kind, _ = audit.attribute(utc(6, 20), windows)
        assert kind == "unattributed"

    def test_unknown_status_owns_no_time(self) -> None:
        windows = windows_for(make_run(1, utc(6), None, status="waiting"))
        assert windows[0].state == "unknown_status"
        kind, _ = audit.attribute(utc(6, 20), windows)
        assert kind == "unattributed"

    def test_row_inside_one_finished_and_one_running_run_is_ambiguous(self) -> None:
        windows = windows_for(
            make_run(1, utc(6), utc(6, 30)),
            make_run(2, utc(6, 10), None, status="in_progress"),
        )
        kind, owners = audit.attribute(utc(6, 15), windows)
        assert kind == "ambiguous"
        assert set(owners) == {1, 2}


class TestMetrics:
    def test_attempted_and_payload_are_separate(self) -> None:
        rows = [
            make_row(1, utc(6, 1), status="summarized"),
            make_row(2, utc(6, 2), status="failed", payload=False, summary=False),
        ]
        counts = audit.count_rows(rows)
        assert counts["rows_in_window"] == 2
        assert counts["analysis_attempted"] == 2
        assert counts["analysis_payload_created"] == 1
        assert counts["analysis_without_payload"] == 1
        assert counts["summarized"] == 1
        assert counts["failed"] == 1

    def test_rates_use_their_own_denominator(self) -> None:
        rows = [
            make_row(1, utc(6, 1), status="summarized"),
            make_row(2, utc(6, 2), status="failed", payload=False, summary=False),
            make_row(3, utc(6, 3), status="summarized"),
        ]
        counts = audit.count_rows(rows)
        assert audit.rate(counts["summarized"], counts["analysis_attempted"]) == 66.7
        assert audit.rate(counts["summarized"], counts["analysis_payload_created"]) == 100.0

    def test_rate_of_zero_denominator_is_none(self) -> None:
        assert audit.rate(0, 0) is None

    def test_parked_covers_all_parking_statuses(self) -> None:
        rows = [
            make_row(1, utc(6, 1), status="arabic_residue_blocked", reason="arabic_residue"),
            make_row(2, utc(6, 2), status="flagged_for_review", reason="injection_detected"),
            make_row(3, utc(6, 3), status="rejected", summary=False, reason="irrelevant_verdict"),
            make_row(4, utc(6, 4), status="latin_leakage_blocked", reason="latin_leakage"),
        ]
        counts = audit.count_rows(rows)
        assert counts["parked"] == 3
        assert counts["residue_blocked"] == 1
        assert counts["latin_leakage_blocked"] == 1
        assert counts["flagged"] == 1
        assert counts["rejected_with_summary"] == 0
        assert counts["rejected_without_summary"] == 1

    def test_summary_count_is_independent_of_status(self) -> None:
        rows = [make_row(1, utc(6, 1), status="rejected", summary=True)]
        counts = audit.count_rows(rows)
        assert counts["rejected"] == 1
        assert counts["with_persian_summary"] == 1


class TestAudit:
    def test_every_row_lands_in_exactly_one_bucket(self) -> None:
        runs = [
            make_run(1, utc(6), utc(6, 30)),
            make_run(2, utc(6, 20), utc(6, 50)),
            make_run(3, utc(7), None, status="in_progress"),
        ]
        windows = windows_for(*runs)
        rows = [
            make_row(1, utc(5), status="expired", attempt_count=0, payload=False, summary=False),
            make_row(2, utc(6, 5)),
            make_row(3, utc(6, 25)),
            make_row(4, utc(7, 10)),
        ]
        records, summary, ambiguous = audit.audit(runs, windows, rows, utc(9, 30))
        by_id = {record["run_id"]: record for record in records}
        assert by_id[1]["rows_in_window"] == 1
        assert by_id[2]["rows_in_window"] == 0
        # Run 3 is still running, so it has no final count at all.
        assert by_id[3]["rows_in_window"] is None
        assert summary["ambiguous_rows"] == 1
        assert summary["in_progress_rows"] == 1
        assert summary["unattributed_rows"] == 1
        # Nothing is lost: the buckets plus the assigned rows are the whole input.
        assigned = sum(by_id[run_id]["rows_in_window"] or 0 for run_id in by_id)
        assert assigned + summary["ambiguous_rows"] + summary["in_progress_rows"] + (
            summary["unattributed_rows"]
        ) == len(rows)

    def test_open_run_has_no_counts(self) -> None:
        runs = [make_run(1, utc(6), None, status="in_progress")]
        windows = windows_for(*runs)
        records, _, _ = audit.audit(runs, windows, [make_row(1, utc(6, 5))], utc(7))
        record = records[0]
        assert record["state"] == "in_progress"
        assert record["analysis_attempted"] is None
        assert record["summarized"] is None
        assert record["summary_rate"] is None

    def test_queued_run_is_not_reported_as_running(self) -> None:
        runs = [make_run(1, utc(6), None, status="queued")]
        windows = windows_for(*runs)
        records, summary, ambiguous = audit.audit(runs, windows, [make_row(1, utc(6, 5))], utc(7))
        assert records[0]["state"] == "not_started"
        assert summary["in_progress_rows"] == 0
        assert summary["unattributed_rows"] == 1

    def test_last_run_window_ends_at_its_completion(self) -> None:
        runs = [make_run(1, utc(6), utc(6, 30))]
        windows = windows_for(*runs)
        records, summary, ambiguous = audit.audit(runs, windows, [make_row(1, utc(6, 45))], utc(7))
        assert records[0]["rows_in_window"] == 0
        assert summary["unattributed_rows"] == 1

    def test_retried_row_is_counted_once_in_its_last_attempt(self) -> None:
        runs = [
            make_run(1, utc(6), utc(6, 30)),
            make_run(2, utc(7), utc(7, 30)),
        ]
        windows = windows_for(*runs)
        rows = [make_row(1, utc(7, 10), attempt_count=2)]
        records, _, _ = audit.audit(runs, windows, rows, utc(8))
        by_id = {record["run_id"]: record for record in records}
        assert by_id[1]["rows_in_window"] == 0
        assert by_id[2]["rows_in_window"] == 1

    def test_run_without_rows_reports_zeros(self) -> None:
        runs = [make_run(1, utc(6), utc(6, 30))]
        windows = windows_for(*runs)
        records, _, _ = audit.audit(runs, windows, [], utc(7))
        assert records[0]["rows_in_window"] == 0
        assert records[0]["summary_rate"] is None

    def test_legacy_columns_keep_the_old_sequential_rule(self) -> None:
        runs = [
            make_run(1, utc(6), utc(6, 30)),
            make_run(2, utc(7), utc(7, 10)),
        ]
        windows = windows_for(*runs)
        rows = [make_row(1, utc(6, 40), status="summarized")]
        records, _, _ = audit.audit(runs, windows, rows, utc(8))
        by_id = {record["run_id"]: record for record in records}
        # The new rule leaves the row unattributed; the old rule pushed it into run 1.
        assert by_id[1]["rows_in_window"] == 0
        assert by_id[1]["legacy_summarized"] == 1

    def test_csv_columns_keep_legacy_names(self) -> None:
        runs = [make_run(1, utc(6), utc(6, 30), sha="a" * 40)]
        windows = windows_for(*runs)
        records, _, _ = audit.audit(runs, windows, [make_row(1, utc(6, 5))], utc(7))
        for column in audit.LEGACY_COLUMNS:
            assert column in records[0]
        for column in audit.NEW_COLUMNS:
            assert column in records[0]


class TestPhase:
    def test_missing_sha_is_unknown_not_pre_p1p2(self, tmp_path: Path) -> None:
        phase, reason = audit.phase_of("0" * 40, tmp_path)
        assert phase == "unknown"
        assert reason == "sha_not_in_local_repo"

    def test_empty_sha_is_unknown(self) -> None:
        phase, reason = audit.phase_of("", Path("."))
        assert phase == "unknown"
        assert reason == "no_sha"

    def test_known_sha_uses_ancestry(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(audit, "git_is_ancestor", lambda sha, ref, root: ref == audit.P4_MERGE)
        assert audit.phase_of("a" * 40, Path(".")) == ("P1_P2_P4", "")

        monkeypatch.setattr(
            audit,
            "git_is_ancestor",
            lambda sha, ref, root: ref == audit.P1P2_MERGE,
        )
        assert audit.phase_of("a" * 40, Path(".")) == ("P1_P2", "")

        monkeypatch.setattr(audit, "git_is_ancestor", lambda sha, ref, root: False)
        assert audit.phase_of("a" * 40, Path(".")) == ("pre_P1_P2", "")

    def test_git_that_cannot_answer_is_unknown(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(audit, "git_is_ancestor", lambda sha, ref, root: None)
        phase, reason = audit.phase_of("a" * 40, Path("."))
        assert phase == "unknown"
        assert reason == "sha_not_in_local_repo"


class TestWindows:
    def test_start_falls_back_to_created_at(self) -> None:
        run = make_run(1, utc(6), utc(6, 30))
        run["run_started_at"] = None
        windows = audit.build_windows([run])
        assert windows[0].started == utc(6)
        assert run["_start_source"] == "created_at"

    def test_end_is_unknown_for_a_completed_run_without_updated_at(self) -> None:
        run = make_run(1, utc(6), None, status="completed")
        run["updated_at"] = None
        windows = audit.build_windows([run])
        assert windows[0].state == "unknown_status"
        assert windows[0].claims_time is False

    def test_windows_are_sorted_by_start(self) -> None:
        runs = [make_run(2, utc(7), utc(7, 30)), make_run(1, utc(6), utc(6, 30))]
        windows = audit.build_windows(runs)
        assert [window.run_id for window in windows] == [1, 2]

    def test_open_interval_extends_to_the_present(self) -> None:
        windows = windows_for(make_run(1, utc(6), None, status="in_progress"))
        assert windows[0].covers(BASE + timedelta(hours=5))


class TestAmbiguousTracking:
    def test_ambiguous_record_has_required_fields(self) -> None:
        runs = [
            make_run(1, utc(6), utc(6, 30)),
            make_run(2, utc(6, 20), utc(6, 50)),
        ]
        windows = windows_for(*runs)
        rows = [make_row(7, utc(6, 25))]
        records = audit.ambiguous_records(rows, windows)
        assert len(records) == 1
        record = records[0]
        assert record["article_id"] == 7
        assert record["attribution_timestamp"] == "2026-12-11T06:25:00Z"
        assert record["attribution"] == "ambiguous"
        assert record["candidate_run_ids"] == "1;2"

    def test_ambiguous_rows_are_not_double_counted(self) -> None:
        runs = [
            make_run(1, utc(6), utc(6, 30)),
            make_run(2, utc(6, 20), utc(6, 50)),
        ]
        windows = windows_for(*runs)
        rows = [make_row(1, utc(6, 5)), make_row(2, utc(6, 25))]
        records, summary, ambiguous = audit.audit(runs, windows, rows, utc(9, 30))
        by_id = {record["run_id"]: record for record in records}
        assert by_id[1]["rows_in_window"] == 1
        assert by_id[2]["rows_in_window"] == 0
        assert summary["ambiguous_rows"] == 1
        assert len(ambiguous) == 1
        assert len(ambiguous) == summary["ambiguous_rows"]

    def test_each_ambiguous_row_is_recorded_once(self) -> None:
        runs = [
            make_run(1, utc(6), utc(6, 30)),
            make_run(2, utc(6, 20), utc(6, 50)),
        ]
        windows = windows_for(*runs)
        rows = [make_row(i, utc(6, 25)) for i in range(3)]
        records = audit.ambiguous_records(rows, windows)
        ids = [record["article_id"] for record in records]
        assert ids == [0, 1, 2]
        assert len(ids) == len(set(ids))


class TestPagination:
    def test_complete_when_total_count_matches(self, monkeypatch: pytest.MonkeyPatch) -> None:
        since = utc(6)
        run = make_run(1, utc(6), utc(6, 10))
        payload = {"total_count": 1, "workflow_runs": [run]}
        monkeypatch.setattr(audit, "api_get", lambda url, token: payload)
        runs, info = audit.fetch_runs("token", since)
        assert len(runs) == 1
        assert info["total_count"] == 1
        assert info["complete"] is True

    def test_incomplete_when_total_count_is_larger(self, monkeypatch: pytest.MonkeyPatch) -> None:
        since = utc(6)
        run = make_run(1, utc(6), utc(6, 10))
        payload = {"total_count": 5, "workflow_runs": [run]}
        monkeypatch.setattr(audit, "api_get", lambda url, token: payload)
        runs, info = audit.fetch_runs("token", since)
        assert len(runs) == 1
        assert info["total_count"] == 5
        assert info["complete"] is False
        assert info["stop_reason"] == "total_count_mismatch"


class TestMarkdown:
    def test_markdown_contains_audit_limitations(self) -> None:
        meta = {
            "generated_utc": "2026-12-11T09:04:06Z",
            "window_start_utc": "2026-12-03T09:04:06Z",
            "window_end_utc": "2026-12-11T09:04:06Z",
            "runs_fetched": 1,
            "total_count": 1,
            "pages": 1,
            "complete": True,
            "stop_reason": "last_page",
            "rows_read": 0,
        }
        text = "\n".join(audit.render_markdown([], {}, meta))
        assert "## Audit limitations" in text
        assert "updated_at" in text
        assert "attempt_count" in text
        assert "last_attempt_at" in text
        assert "of 1 (GitHub total_count)" in text

    def test_markdown_marks_mixed_transition_run(self) -> None:
        record = {
            "run_id": 48745439692,
            "started_utc": "2026-12-11T08:30:29Z",
            "ended_utc": "2026-12-11T08:38:51Z",
            "trigger": "schedule",
            "sha": "aca019e6",
            "phase": "P1_P2_P4",
            "state": "completed",
            "class": "mixed",
            "analysis_attempted": 35,
            "analysis_payload_created": 31,
            "analysis_without_payload": 4,
            "summarized": 7,
            "rejected": 22,
            "parked": 0,
            "failed": 0,
            "summary_rate": 24.1,
            "summary_rate_payload": 24.1,
        }
        meta = {
            "generated_utc": "2026-12-11T09:04:06Z",
            "window_start_utc": "2026-12-03T09:04:06Z",
            "window_end_utc": "2026-12-11T09:04:06Z",
            "runs_fetched": 1,
            "total_count": 1,
            "pages": 1,
            "complete": True,
            "stop_reason": "last_page",
            "rows_read": 0,
        }
        text = "\n".join(audit.render_markdown([record], {}, meta))
        assert "## Transition run" in text
        assert "35 attempted, 31 with payload, 4 without payload" in text
