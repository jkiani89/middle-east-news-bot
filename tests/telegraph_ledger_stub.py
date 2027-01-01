"""Permissive in-memory Ledger double for existing publisher unit tests.

The real contract is covered by integration tests against the real Ledger table.
Existing Phase 2T.7/2T.8A tests use fake sessions; they attach this object as
``session.publication_ledger`` so the production path stays unchanged while those
unit tests remain focused on page rendering and recovery behavior.
"""

from __future__ import annotations

from typing import Any


class InMemoryPublicationLedger:
    def __init__(self) -> None:
        self.runs: dict[str, dict[str, Any]] = {}
        self.children: dict[str, dict[str, Any]] = {}
        self.calls: list[tuple[str, Any]] = []

    async def begin_run(
        self,
        *,
        run_id: str,
        run_scope: str,
        child_scope: str,
        owner: str,
        requirements: list[dict[str, Any]],
    ) -> None:
        self.runs[run_id] = {
            "status": "in_flight",
            "run_scope": run_scope,
            "child_scope": child_scope,
            "owner": owner,
            "requirements": list(requirements),
            "bindings": {},
        }
        self.calls.append(("begin_run", run_id))

    async def begin_child(
        self,
        *,
        run_id: str,
        requirement_id: str,
        operation_id: str,
        kind: str,
        path: str,
        target: str,
        expected_content_hash: str,
    ) -> None:
        run = self.runs[run_id]
        run["bindings"].setdefault(
            requirement_id,
            {"expected_content_hash": expected_content_hash, "bound_operation_id": operation_id},
        )
        self.children[operation_id] = {
            "run_id": run_id,
            "requirement_id": requirement_id,
            "kind": kind,
            "path": path,
            "target": target,
            "expected_content_hash": expected_content_hash,
            "status": "in_flight",
        }
        self.calls.append(("begin_child", operation_id))

    async def finish_child(
        self,
        operation_id: str,
        *,
        outcome: str,
        result_ref: str | None = None,
        error_code: str | None = None,
        failure_stage: str | None = None,
        event_id: str | None = None,
    ) -> None:
        child = self.children[operation_id]
        child["status"] = outcome
        child["result_ref"] = result_ref
        child["error_code"] = error_code
        child["failure_stage"] = failure_stage
        child["event_id"] = event_id
        self.calls.append(("finish_child", operation_id, outcome))

    async def finish_run(self, run_id: str, *, result_ref: str) -> None:
        self.runs[run_id]["status"] = "published"
        self.runs[run_id]["result_ref"] = result_ref
        self.calls.append(("finish_run", run_id))

    async def fail_run(
        self,
        run_id: str,
        *,
        outcome: str,
        error_code: str | None = None,
        event_id: str | None = None,
        failure_stage: str | None = None,
    ) -> None:
        self.runs[run_id]["status"] = outcome
        self.runs[run_id]["error_code"] = error_code
        self.runs[run_id]["event_id"] = event_id
        self.runs[run_id]["failure_stage"] = failure_stage
        self.calls.append(("fail_run", run_id, outcome))
