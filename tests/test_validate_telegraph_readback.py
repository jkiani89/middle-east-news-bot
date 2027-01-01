"""Network-free tests for scripts/validate_telegraph_readback.py."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import scripts.validate_telegraph_readback as mod
from app.reports.telegraph_client import TelegraphError
from app.reports.telegraph_content_hash import prepare_telegraph_content


class _FakeClient:
    def __init__(
        self,
        *,
        create_exc=None,
        get_response=None,
        page_path="probe-page",
        existing_pages=None,
        listing_complete=True,
        listing_exc=None,
    ):
        self._create_exc = create_exc
        self._get_response = get_response
        self._page_path = page_path
        self._existing_pages = existing_pages or []
        self._listing_complete = listing_complete
        self._listing_exc = listing_exc
        self.create_calls = 0
        self.get_calls = 0
        self.edit_calls = 0
        self.delete_calls = 0
        self.list_calls = 0

    async def list_pages_until_end(self):
        self.list_calls += 1
        if self._listing_exc is not None:
            raise self._listing_exc
        return self._existing_pages, self._listing_complete

    async def create_page(self, *, title, content):
        self.create_calls += 1
        if self._create_exc is not None:
            raise self._create_exc
        return SimpleNamespace(
            path=self._page_path,
            url=f"https://telegra.ph/{self._page_path}",
            title=title,
        )

    async def get_page(self, path, return_content=False):
        self.get_calls += 1
        return self._get_response

    async def edit_page(self, *args, **kwargs):  # must never be called
        self.edit_calls += 1
        raise AssertionError("edit_page must never be called")

    async def delete_page(self, *args, **kwargs):  # must never be called
        self.delete_calls += 1
        raise AssertionError("delete_page must never be called")


def _run(tmp_path: Path, client, env=None, read_existing=False):
    evidence_path = tmp_path / "evidence.json"

    async def _go():
        return await mod.main(
            client_factory=lambda _token: client,
            evidence_path=evidence_path,
            env={} if env is None else env,
            read_existing=read_existing,
        )

    code = asyncio.run(_go())
    return code, evidence_path


def test_missing_token_exits_2_without_creating_client(tmp_path, capsys):
    called = {"factory": False}

    def factory(_token):
        called["factory"] = True
        raise AssertionError("client must not be built without a token")

    code = asyncio.run(
        mod.main(
            client_factory=factory,
            evidence_path=tmp_path / "evidence.json",
            env={},
        )
    )
    out = capsys.readouterr().out

    assert code == 2
    assert called["factory"] is False
    assert "TELEGRAPH_ACCESS_TOKEN is not set" in out
    assert not (tmp_path / "evidence.json").exists()


def test_unique_token_value_never_appears_in_output_or_evidence(tmp_path, capsys):
    marker = "UNIQUE-TOKEN-MARKER-XYZ-987"
    prepared = prepare_telegraph_content(mod._test_nodes())
    client = _FakeClient(get_response={"path": "probe-page", "content": prepared.to_nodes()})
    code, evidence_path = _run(tmp_path, client, env={"TELEGRAPH_ACCESS_TOKEN": marker})
    out = capsys.readouterr().out
    text = evidence_path.read_text(encoding="utf-8")

    assert code == 0
    assert marker not in out
    assert marker not in text


def test_existing_probe_page_blocks_create(tmp_path, capsys):
    client = _FakeClient(
        existing_pages=[
            {
                "path": "old-probe",
                "url": "https://telegra.ph/old-probe",
                "title": "READBACK-VALIDATION-V3-20260101T000000Z",
            }
        ]
    )
    code, evidence_path = _run(tmp_path, client, env={"TELEGRAPH_ACCESS_TOKEN": "tok"})
    out = capsys.readouterr().out
    evidence = __import__("json").loads(evidence_path.read_text(encoding="utf-8"))

    assert code == 1
    assert evidence["status"] == "ALREADY_EXISTS"
    assert evidence["existing_probe_pages"][0]["path"] == "old-probe"
    assert client.list_calls == 1
    assert client.create_calls == 0
    assert client.get_calls == 0
    assert client.edit_calls == 0
    assert client.delete_calls == 0
    assert "ALREADY_EXISTS" in out


def test_listing_error_marks_check_unknown_and_blocks_create(tmp_path, capsys):
    exc = TelegraphError(
        "getPageList failed with secret-token-leak",
        category="http_status",
        status_code=500,
        remote_outcome="not_applicable",
        retryable=True,
    )
    client = _FakeClient(listing_exc=exc)
    code, evidence_path = _run(tmp_path, client, env={"TELEGRAPH_ACCESS_TOKEN": "tok"})
    out = capsys.readouterr().out
    evidence = __import__("json").loads(evidence_path.read_text(encoding="utf-8"))

    assert code == 1
    assert evidence["status"] == "CHECK_UNKNOWN"
    assert evidence["error"]["type"] == "TelegraphError"
    assert evidence["error"]["category"] == "http_status"
    assert client.list_calls == 1
    assert client.create_calls == 0
    assert client.get_calls == 0
    assert "secret-token-leak" not in evidence_path.read_text(encoding="utf-8")
    assert "secret-token-leak" not in out


def test_incomplete_listing_marks_check_unknown_and_blocks_create(tmp_path, capsys):
    client = _FakeClient(listing_complete=False)
    code, evidence_path = _run(tmp_path, client, env={"TELEGRAPH_ACCESS_TOKEN": "tok"})
    capsys.readouterr()
    evidence = __import__("json").loads(evidence_path.read_text(encoding="utf-8"))

    assert code == 1
    assert evidence["status"] == "CHECK_UNKNOWN"
    assert evidence["error"]["type"] == "ListingIncomplete"
    assert client.list_calls == 1
    assert client.create_calls == 0


def test_probe_page_on_later_listing_page_blocks_create(tmp_path, monkeypatch):
    from app.reports import telegraph_client as client_mod

    monkeypatch.setattr(client_mod, "PAGE_LIST_PAGE_SIZE", 2)

    pages = [
        {
            "path": "p1",
            "url": "https://telegra.ph/p1",
            "title": "other-1",
        },
        {
            "path": "p2",
            "url": "https://telegra.ph/p2",
            "title": "other-2",
        },
        {
            "path": "p3",
            "url": "https://telegra.ph/p3",
            "title": "READBACK-VALIDATION-V3-20260101T000000Z",
        },
    ]

    class _PagedClient(client_mod.TelegraphClient):
        async def _call(self, method, **params):
            assert method == "getPageList"
            offset = params.get("offset", 0)
            limit = params.get("limit", client_mod.PAGE_LIST_PAGE_SIZE)
            if limit == 1:
                return {"pages": pages[:1], "total_count": len(pages)}
            return {
                "pages": pages[offset : offset + limit],
                "total_count": len(pages),
            }

    async def _go():
        client = _PagedClient(access_token="tok", allow_account_creation=False)
        return await mod.validate_with_client(client, evidence_path=tmp_path / "e.json")

    evidence, code = asyncio.run(_go())

    assert code == 1
    assert evidence["status"] == "ALREADY_EXISTS"
    assert evidence["existing_probe_pages"][0]["path"] == "p3"


def test_create_error_is_sanitized_and_not_retried(tmp_path, capsys):
    secret_marker = "SUPER-SECRET-TOKEN-VALUE"
    exc = TelegraphError(
        f"Telegraph createPage rejected: Bearer {secret_marker}",
        category="api_rejected",
        status_code=400,
        remote_outcome="confirmed",
    )
    client = _FakeClient(create_exc=exc)
    code, evidence_path = _run(tmp_path, client, env={"TELEGRAPH_ACCESS_TOKEN": "tok"})
    out = capsys.readouterr().out
    text = evidence_path.read_text(encoding="utf-8")

    assert code == 1
    assert client.create_calls == 1
    assert client.edit_calls == 0
    assert client.delete_calls == 0
    assert secret_marker not in text
    assert secret_marker not in out
    assert "SUPER-SECRET" not in out


def test_create_unknown_marks_unknown_and_never_retries(tmp_path, capsys):
    exc = TelegraphError(
        "Telegraph createPage timeout: secret-token-leak",
        category="timeout",
        remote_outcome="unknown",
        retryable=True,
    )
    client = _FakeClient(create_exc=exc)
    code, evidence_path = _run(tmp_path, client, env={"TELEGRAPH_ACCESS_TOKEN": "tok"})
    out = capsys.readouterr().out
    evidence = __import__("json").loads(evidence_path.read_text(encoding="utf-8"))

    assert code == 1
    assert client.create_calls == 1  # one attempt only, no retry
    assert client.get_calls == 0
    assert evidence["status"] == "CREATE_UNKNOWN"
    assert evidence["error"]["type"] == "TelegraphError"
    assert evidence["error"]["category"] == "timeout"
    assert evidence["error"]["remote_outcome"] == "unknown"
    assert "secret-token-leak" not in evidence_path.read_text(encoding="utf-8")
    assert "secret-token-leak" not in out


def test_hash_match_reports_validated(tmp_path, capsys):
    prepared = prepare_telegraph_content(mod._test_nodes())
    response = {"path": "probe-page", "content": prepared.to_nodes()}
    client = _FakeClient(get_response=response)
    code, evidence_path = _run(tmp_path, client, env={"TELEGRAPH_ACCESS_TOKEN": "tok"})
    out = capsys.readouterr().out
    evidence = __import__("json").loads(evidence_path.read_text(encoding="utf-8"))

    assert code == 0
    assert evidence["status"] == "VALIDATED"
    assert evidence["hashes_equal"] is True
    assert evidence["verification_status"] == "VERIFIED_MATCH"
    assert client.create_calls == 1
    assert client.get_calls == 1
    assert client.edit_calls == 0
    assert client.delete_calls == 0
    # stdout has no node diff and no token value
    assert "node_diff" not in out
    assert '"tok"' not in out


def test_hash_mismatch_reports_diff_only_in_file(tmp_path, capsys):
    prepared = prepare_telegraph_content(mod._test_nodes())
    altered_nodes = prepared.to_nodes()
    altered_nodes[0]["children"] = ["CHANGED-TITLE"]
    client = _FakeClient(get_response={"path": "probe-page", "content": altered_nodes})
    code, evidence_path = _run(tmp_path, client, env={"TELEGRAPH_ACCESS_TOKEN": "tok"})
    out = capsys.readouterr().out
    evidence = __import__("json").loads(evidence_path.read_text(encoding="utf-8"))

    assert code == 1
    assert evidence["status"] == "MISMATCH"
    assert evidence["hashes_equal"] is False
    assert evidence["node_diff"] is not None
    assert evidence["node_diff"]["prepared_count"] == len(altered_nodes)
    assert "node_diff" not in out
    assert "CHANGED-TITLE" in evidence_path.read_text(encoding="utf-8")
    assert "CHANGED-TITLE" not in out


def test_get_page_error_is_sanitized(tmp_path, capsys):
    exc = TelegraphError(
        "getPage failed with secret-token-leak",
        category="http_status",
        status_code=503,
        remote_outcome="not_applicable",
        retryable=True,
    )
    client = _FakeClient(get_response=None)
    client.get_page = lambda *a, **k: _raise(exc)  # type: ignore[assignment]
    code, evidence_path = _run(tmp_path, client, env={"TELEGRAPH_ACCESS_TOKEN": "tok"})
    out = capsys.readouterr().out
    evidence = __import__("json").loads(evidence_path.read_text(encoding="utf-8"))

    assert code == 1
    assert evidence["status"] == "GETPAGE_FAILED"
    assert evidence["error"]["type"] == "TelegraphError"
    assert client.create_calls == 1
    assert client.edit_calls == 0
    assert client.delete_calls == 0
    assert "secret-token-leak" not in evidence_path.read_text(encoding="utf-8")
    assert "secret-token-leak" not in out


async def _raise(exc):
    raise exc


def test_validate_with_client_never_calls_edit_or_delete_on_match(tmp_path):
    prepared = prepare_telegraph_content(mod._test_nodes())
    client = _FakeClient(get_response={"path": "probe-page", "content": prepared.to_nodes()})
    evidence, code = asyncio.run(mod.validate_with_client(client, evidence_path=tmp_path / "e.json"))

    assert code == 0
    assert evidence["status"] == "VALIDATED"
    assert client.edit_calls == 0
    assert client.delete_calls == 0


def test_read_existing_validates_existing_probe_without_create(tmp_path, capsys):
    prepared = prepare_telegraph_content(mod._test_nodes())
    client = _FakeClient(
        existing_pages=[
            {
                "path": "old-probe",
                "url": "https://telegra.ph/old-probe",
                "title": "READBACK-VALIDATION-V3-20260101T000000Z",
            }
        ],
        get_response={"path": "old-probe", "content": prepared.to_nodes()},
    )
    code, evidence_path = _run(
        tmp_path, client, env={"TELEGRAPH_ACCESS_TOKEN": "tok"}, read_existing=True
    )
    out = capsys.readouterr().out
    evidence = __import__("json").loads(evidence_path.read_text(encoding="utf-8"))

    assert code == 0
    assert evidence["status"] == "VALIDATED"
    assert evidence["read_existing"] is True
    assert evidence["path"] == "old-probe"
    assert evidence["hashes_equal"] is True
    assert client.list_calls == 1
    assert client.create_calls == 0
    assert client.get_calls == 1
    assert client.edit_calls == 0
    assert client.delete_calls == 0
    assert "VALIDATED" in out


def test_read_existing_reports_mismatch(tmp_path, capsys):
    prepared = prepare_telegraph_content(mod._test_nodes())
    altered = prepared.to_nodes()
    altered[0]["children"] = ["CHANGED"]
    client = _FakeClient(
        existing_pages=[
            {
                "path": "old-probe",
                "url": "https://telegra.ph/old-probe",
                "title": "READBACK-VALIDATION-V3-20260101T000000Z",
            }
        ],
        get_response={"path": "old-probe", "content": altered},
    )
    code, evidence_path = _run(
        tmp_path, client, env={"TELEGRAPH_ACCESS_TOKEN": "tok"}, read_existing=True
    )
    evidence = __import__("json").loads(evidence_path.read_text(encoding="utf-8"))

    assert code == 1
    assert evidence["status"] == "MISMATCH"
    assert evidence["read_existing"] is True
    assert client.create_calls == 0
    assert client.get_calls == 1


def test_read_existing_with_no_probe_reports_no_existing_probe(tmp_path, capsys):
    client = _FakeClient(existing_pages=[])
    code, evidence_path = _run(
        tmp_path, client, env={"TELEGRAPH_ACCESS_TOKEN": "tok"}, read_existing=True
    )
    evidence = __import__("json").loads(evidence_path.read_text(encoding="utf-8"))

    assert code == 1
    assert evidence["status"] == "NO_EXISTING_PROBE"
    assert client.create_calls == 0
    assert client.get_calls == 0


def test_read_existing_get_page_error_is_sanitized(tmp_path, capsys):
    exc = TelegraphError(
        "getPage failed with secret-token-leak",
        category="http_status",
        status_code=503,
        remote_outcome="not_applicable",
        retryable=True,
    )

    class _ErrClient(_FakeClient):
        async def get_page(self, path, return_content=False):
            self.get_calls += 1
            raise exc

    client = _ErrClient(
        existing_pages=[
            {
                "path": "old-probe",
                "url": "https://telegra.ph/old-probe",
                "title": "READBACK-VALIDATION-V3-20260101T000000Z",
            }
        ]
    )
    code, evidence_path = _run(
        tmp_path, client, env={"TELEGRAPH_ACCESS_TOKEN": "tok"}, read_existing=True
    )
    out = capsys.readouterr().out
    evidence = __import__("json").loads(evidence_path.read_text(encoding="utf-8"))

    assert code == 1
    assert evidence["status"] == "GETPAGE_FAILED"
    assert client.create_calls == 0
    assert client.edit_calls == 0
    assert client.delete_calls == 0
    assert "secret-token-leak" not in evidence_path.read_text(encoding="utf-8")
    assert "secret-token-leak" not in out


def test_workflow_static_safety_guards():
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    text = (root / ".github" / "workflows" / "validate-telegraph-readback.yml").read_text(encoding="utf-8")

    # Manual trigger only.
    assert "workflow_dispatch:" in text
    for bad in ("\npush:", "\npull_request:", "\npull_request_target:", "\nschedule:"):
        assert bad not in text
    # Minimal permission and no write access.
    assert "contents: read" in text
    assert "write" not in text
    # Concurrency without cancel.
    assert "group: validate-telegraph-readback" in text
    assert "cancel-in-progress: false" in text
    # Re-run guard and manual confirmation.
    assert "github.run_attempt" in text
    assert "confirm_single_run" in text
    # The secret is referenced once, in the validation step env only.
    assert text.count("secrets.TELEGRAPH_ACCESS_TOKEN") == 1
    # Evidence upload runs even on failure.
    assert "if: always()" in text
    assert "actions/upload-artifact@v4" in text
    # The workflow pins execution to one approved commit and verifies it before
    # any secret-bearing step.
    assert "APPROVED_VALIDATION_SHA:" in text
    assert "ref: ${{ env.APPROVED_VALIDATION_SHA }}" in text
    assert "Verify checked-out commit matches approved SHA" in text
    verify_pos = text.index("Verify checked-out commit matches approved SHA")
    run_pos = text.index("Run readback validation (one page)")
    assert verify_pos < run_pos
    # The secret is only in the run step; the verify step must not reference it.
    between = text[verify_pos:run_pos]
    assert "TELEGRAPH_ACCESS_TOKEN" not in between
