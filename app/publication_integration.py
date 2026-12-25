"""Telegram public-path integration with the Publication Operation Ledger.

This module contains the shared identity, guard and outcome-classification helpers
for the Phase 2A Telegram core. It does not implement a Gate, an outbox or owner
resolution. Every external send is preceded by a committed ``in_flight`` marker and
followed by an explicit ``published``, ``failed`` or ``unknown`` transition.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Awaitable, Callable
from datetime import date, datetime
from typing import Any

import httpx
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)

from app.publication_operations import (
    AMBIGUOUS_OUTCOME_FAILURE_STAGE,
    STATUS_FAILED,
    STATUS_PUBLISHED,
    STATUS_UNKNOWN,
    OperationConflictError,
    OperationLedgerError,
    ScopeBlockedError,
    begin_operation,
    block_scope_if_pending,
    finish_operation,
    get_operation,
)
from app.reports.telegraph_client import TelegraphRejectedError

CONFIRMED_API_REJECTION_STAGE = "confirmed_api_rejection"
TELEGRAPH_DESTINATION = "telegra.ph"
TELEGRAPH_EDIT_STAGES = frozenset({"edit", "nav", "adopt", "retire"})
_MAX_KEY_LENGTH = 255


class PublicationLedgerAdapter:
    """Thin adapter around the existing Ledger functions with an injectable factory."""

    def __init__(self, session_factory: Any = None) -> None:
        self._session_factory = session_factory

    async def block_scope_if_pending(self, scope_key: str) -> Any:
        return await block_scope_if_pending(
            scope_key, session_factory=self._session_factory
        )

    async def begin_operation(
        self,
        operation_id: str,
        scope_key: str,
        *,
        kind: str,
        path: str,
        target: str,
    ) -> Any:
        return await begin_operation(
            operation_id,
            scope_key,
            kind=kind,
            path=path,
            target=target,
            session_factory=self._session_factory,
        )

    async def finish_operation(
        self,
        operation_id: str,
        *,
        outcome: str,
        result_ref: str | None = None,
        error_code: str | None = None,
        event_id: str | None = None,
        failure_stage: str | None = None,
    ) -> Any:
        return await finish_operation(
            operation_id,
            outcome=outcome,
            result_ref=result_ref,
            error_code=error_code,
            event_id=event_id,
            failure_stage=failure_stage,
            session_factory=self._session_factory,
        )

    async def get_operation(self, operation_id: str) -> Any:
        return await get_operation(
            operation_id, session_factory=self._session_factory
        )


async def ensure_scope_clear(ledger: Any, scope_key: str) -> None:
    blocker = await ledger.block_scope_if_pending(scope_key)
    if blocker is not None:
        raise ScopeBlockedError(scope_key, blocker)


def validate_attempt(attempt: int) -> int:
    if isinstance(attempt, bool) or not isinstance(attempt, int) or attempt < 1:
        raise ValueError("attempt must be a positive integer")
    return attempt


def make_ledger_key(*parts: Any) -> str:
    """Join stable identity fragments and keep the result within column limits."""
    raw = ":".join(str(part) for part in parts)
    if len(raw) <= _MAX_KEY_LENGTH:
        return raw
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]
    return f"{raw[:220]}:{digest}"


def stable_fragment(value: Any, *, max_length: int = 80) -> str:
    raw = str(value)
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", raw).strip("_")
    if safe and safe == raw and len(safe) <= max_length:
        return safe
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
    prefix = safe[: max_length - 13].rstrip("_") if safe else ""
    return f"{prefix}-{digest}" if prefix else digest


def target_fragment(target: Any) -> str:
    return stable_fragment(target, max_length=48)


def content_digest(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:16]


def report_date_fragment(value: Any) -> str:
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, date):
        return value.isoformat()
    return stable_fragment(value, max_length=40)


def telegram_result_ref(chat_id: str | int, message_id: int) -> str:
    return json.dumps(
        {"chat_id": str(chat_id), "message_id": int(message_id)},
        ensure_ascii=False,
        sort_keys=True,
    )


def parse_telegram_result_ref(result_ref: str | None, operation_id: str) -> tuple[str, int]:
    try:
        data = json.loads(result_ref or "")
        return str(data["chat_id"]), int(data["message_id"])
    except Exception as exc:  # noqa: BLE001 - an unreadable proof must fail closed
        raise OperationLedgerError(
            f"published operation {operation_id!r} has an invalid result_ref"
        ) from exc


def classify_telegram_failure(exc: Exception) -> tuple[str, str, str]:
    """Map a Telegram exception to a Ledger outcome.

    Timeouts, connection failures, FloodWait and server errors leave delivery
    ambiguous. Explicit Telegram API rejections of the request are the only
    failures allowed to become ``failed``.
    """
    error_code = type(exc).__name__[:100]
    if isinstance(
        exc,
        (
            TimeoutError,
            TelegramRetryAfter,
            TelegramNetworkError,
            TelegramServerError,
        ),
    ):
        return STATUS_UNKNOWN, error_code, AMBIGUOUS_OUTCOME_FAILURE_STAGE
    if isinstance(exc, TelegramAPIError):
        return STATUS_FAILED, error_code, CONFIRMED_API_REJECTION_STAGE
    if isinstance(exc, httpx.HTTPStatusError) and exc.response is not None:
        status_code = exc.response.status_code
        if 400 <= status_code < 500:
            return STATUS_FAILED, error_code, CONFIRMED_API_REJECTION_STAGE
    return STATUS_UNKNOWN, error_code, AMBIGUOUS_OUTCOME_FAILURE_STAGE


def flag_alert_logical_key(
    entries: list[dict[str, Any]], total: int, max_items: int
) -> str:
    """Stable event identity for one flag alert (article identities, not text)."""
    _ = max_items
    article_ids = sorted(
        {
            str(entry.get("article_id"))
            for entry in entries
            if entry.get("article_id") is not None
        }
    )
    if article_ids:
        payload: Any = {"article_ids": article_ids, "total": int(total)}
    else:
        payload = {"entries": entries, "total": int(total)}
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return f"ids:{content_digest(encoded)}"


def flag_alert_scope_key(
    entries: list[dict[str, Any]], total: int, max_items: int, target: Any
) -> str:
    return make_ledger_key(
        "telegram:flag_alert",
        stable_fragment(flag_alert_logical_key(entries, total, max_items)),
        target_fragment(target),
    )


def daily_card_logical_key(
    *, operation_key: str | None, filename: str, caption: str
) -> str:
    """Stable daily-card identity: explicit date key, else date in filename."""
    if operation_key:
        return str(operation_key)
    match = re.search(r"(\d{4}-\d{2}-\d{2})", filename or "")
    if match:
        return f"date:{match.group(1)}"
    return f"file:{stable_fragment(filename or 'daily_card')}"


def daily_card_scope_key(logical_key: str) -> str:
    return make_ledger_key("telegram:daily_card", stable_fragment(logical_key))


def slot_operation_key(report_date: Any, slot_hour: int) -> str:
    return f"slot:{report_date_fragment(report_date)}:{int(slot_hour)}"


def report_scope_key(operation_key: str, primary_target: Any) -> str:
    return make_ledger_key(
        "telegram:report",
        stable_fragment(operation_key),
        target_fragment(primary_target),
    )


def admin_scope_key(operation_key: str, admin_target: Any) -> str:
    return make_ledger_key(
        "telegram:admin",
        stable_fragment(operation_key),
        target_fragment(admin_target),
    )


def admin_alert_scope_key(alert_type: str, event_id: str, target: Any) -> str:
    return make_ledger_key(
        "telegram:admin_alert",
        stable_fragment(alert_type),
        stable_fragment(event_id),
        target_fragment(target),
    )


def telegram_event_id(operation_id: str, error_code: str) -> str:
    digest = hashlib.sha256(f"{operation_id}:{error_code}".encode()).hexdigest()[:32]
    return f"telegram:{error_code[:40]}:{digest}"[:128]


async def existing_published_entry(
    ledger: Any,
    operation_id: str,
    *,
    entry_type: str,
) -> dict[str, Any] | None:
    """Return a sent-entry reconstructed from Ledger, or ``None`` when unseen.

    A non-published existing row is never sent again. The caller receives the
    same conflict error that ``begin_operation`` would raise for identity reuse.
    """
    existing = await ledger.get_operation(operation_id)
    if existing is None:
        return None
    if existing.status != STATUS_PUBLISHED:
        raise OperationConflictError(
            f"operation_id {operation_id!r} already exists with status "
            f"{existing.status!r}; reuse is rejected"
        )
    chat_id, message_id = parse_telegram_result_ref(
        existing.result_ref, operation_id
    )
    return {"chat_id": chat_id, "message_id": message_id, "type": entry_type}


def telegraph_scope_key(
    report_date: Any, slot_hour: int, destination: str = TELEGRAPH_DESTINATION
) -> str:
    """One scope per report slot: any ambiguous write blocks the rest of the slot."""
    return make_ledger_key(
        "telegraph:slot",
        report_date_fragment(report_date),
        f"{int(slot_hour):02d}",
        target_fragment(destination or TELEGRAPH_DESTINATION),
    )


def telegraph_content_hash(title: str, content: list[dict[str, Any]]) -> str:
    """Stable fingerprint of one logical page revision (title plus full content)."""
    encoded = json.dumps(
        {"title": title, "content": content},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def telegraph_topic_create_operation_id(
    report_date: Any,
    slot_hour: int,
    topic_key: str,
    part: int,
    destination: str = TELEGRAPH_DESTINATION,
) -> str:
    """Stable create identity: content changes never start a second create.

    The content fingerprint belongs in the published result evidence, not in the
    identity. A lost report path must still resolve to the same Ledger operation.
    """
    return make_ledger_key(
        "telegraph",
        report_date_fragment(report_date),
        f"{int(slot_hour):02d}",
        "topic",
        stable_fragment(topic_key),
        f"part:{int(part)}",
        "create",
        target_fragment(destination or TELEGRAPH_DESTINATION),
    )


def telegraph_topic_edit_operation_id(
    report_date: Any,
    slot_hour: int,
    stage: str,
    *,
    topic_key: str,
    part: int,
    content_hash: str,
    destination: str = TELEGRAPH_DESTINATION,
) -> str:
    if stage not in TELEGRAPH_EDIT_STAGES:
        raise ValueError(f"unknown Telegraph edit stage {stage!r}")
    return make_ledger_key(
        "telegraph",
        report_date_fragment(report_date),
        f"{int(slot_hour):02d}",
        "topic",
        stable_fragment(topic_key),
        f"part:{int(part)}",
        stage,
        stable_fragment(content_hash, max_length=64),
        target_fragment(destination or TELEGRAPH_DESTINATION),
    )


def telegraph_index_operation_id(
    report_date: Any,
    slot_hour: int,
    action: str,
    *,
    content_hash: str | None = None,
    destination: str = TELEGRAPH_DESTINATION,
) -> str:
    """Index create identity is stable per slot; edit identity tracks content.

    ``content_hash`` is required for edits only. For creates it is evidence stored in
    the result reference, never part of the operation identity.
    """
    if action not in ("create", "edit"):
        raise ValueError(f"unknown Telegraph index action {action!r}")
    if action == "edit" and not content_hash:
        raise ValueError("Telegraph index edit requires content_hash")
    parts: list[Any] = [
        "telegraph",
        report_date_fragment(report_date),
        f"{int(slot_hour):02d}",
        "index",
        action,
    ]
    if action == "edit":
        parts.append(stable_fragment(content_hash, max_length=64))
    parts.append(target_fragment(destination or TELEGRAPH_DESTINATION))
    return make_ledger_key(*parts)


def telegraph_result_ref(
    path: str, url: str, *, content_hash: str | None = None
) -> str:
    payload: dict[str, str] = {"path": str(path or ""), "url": str(url or "")}
    if content_hash:
        payload["content_hash"] = content_hash
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


def parse_telegraph_result_ref(
    result_ref: str | None, operation_id: str
) -> tuple[str, str, str | None]:
    try:
        data = json.loads(result_ref or "")
        path = str(data.get("path") or "")
        url = str(data.get("url") or "")
        content_hash = data.get("content_hash")
    except Exception as exc:  # noqa: BLE001 - an unreadable proof must fail closed
        raise OperationLedgerError(
            f"published Telegraph operation {operation_id!r} has an invalid result_ref"
        ) from exc
    if not isinstance(data, dict) or not path:
        raise OperationLedgerError(
            f"published Telegraph operation {operation_id!r} has no page path"
        )
    return path, url or f"https://telegra.ph/{path}", (
        str(content_hash) if content_hash else None
    )


def classify_telegraph_failure(exc: Exception) -> tuple[str, str, str]:
    """Map a Telegraph exception to a Ledger outcome.

    Only an explicit API rejection (``ok=false``, including in an HTTP 4xx response)
    is a confirmed non-publication; a bare 4xx without that body and every other
    failure stay ``unknown``. When in doubt, the outcome is ambiguous.
    """
    error_code = type(exc).__name__[:100]
    if isinstance(exc, TelegraphRejectedError):
        return STATUS_FAILED, error_code, CONFIRMED_API_REJECTION_STAGE
    return STATUS_UNKNOWN, error_code, AMBIGUOUS_OUTCOME_FAILURE_STAGE


def telegraph_event_id(operation_id: str, error_code: str) -> str:
    digest = hashlib.sha256(f"{operation_id}:{error_code}".encode()).hexdigest()[:32]
    return f"telegraph:{error_code[:40]}:{digest}"[:128]


async def execute_ledgered_telegraph_call(
    *,
    ledger: Any,
    operation_id: str,
    scope_key: str,
    kind: str,
    path: str,
    target: str,
    call: Callable[[], Awaitable[Any]],
    before_call: Callable[[], Awaitable[None]] | None = None,
    content_hash: str | None = None,
    fallback_path: str | None = None,
) -> Any:
    """Commit the marker, call Telegraph once, then record the outcome.

    ``before_call`` runs after the committed marker and before the external request
    (for example the optional ``pending_create`` record). A failure there leaves the
    committed ``in_flight`` marker blocking. A completion write failure propagates
    while the marker remains blocking; the side effect is never repeated here.
    """
    await ledger.begin_operation(
        operation_id,
        scope_key,
        kind=kind,
        path=path,
        target=target,
    )

    if before_call is not None:
        try:
            await before_call()
        except Exception as exc:  # noqa: BLE001 - no external call may follow
            raise OperationLedgerError(
                f"pre-send marker for {operation_id!r} failed; the committed "
                f"in_flight marker remains blocking: {exc}"
            ) from exc

    try:
        page = await call()
    except Exception as exc:
        outcome, error_code, failure_stage = classify_telegraph_failure(exc)
        if outcome == STATUS_FAILED:
            await ledger.finish_operation(
                operation_id,
                outcome=STATUS_FAILED,
                error_code=error_code,
                failure_stage=failure_stage,
            )
        else:
            await ledger.finish_operation(
                operation_id,
                outcome=STATUS_UNKNOWN,
                error_code=error_code,
                event_id=telegraph_event_id(operation_id, error_code),
                failure_stage=failure_stage,
            )
        raise

    result_path = str(getattr(page, "path", "") or fallback_path or "")
    result_url = str(getattr(page, "url", "") or "")
    if not result_path:
        error_code = "TelegraphMissingPath"
        await ledger.finish_operation(
            operation_id,
            outcome=STATUS_UNKNOWN,
            error_code=error_code,
            event_id=telegraph_event_id(operation_id, error_code),
            failure_stage=AMBIGUOUS_OUTCOME_FAILURE_STAGE,
        )
        raise OperationLedgerError(
            f"Telegraph call for operation {operation_id!r} returned no page path; "
            "the operation is recorded as unknown"
        )
    await ledger.finish_operation(
        operation_id,
        outcome=STATUS_PUBLISHED,
        result_ref=telegraph_result_ref(
            result_path, result_url, content_hash=content_hash
        ),
    )
    return page


async def execute_ledgered_telegram_send(
    *,
    ledger: Any,
    operation_id: str,
    scope_key: str,
    kind: str,
    path: str,
    target: str,
    send: Callable[[], Awaitable[Any]],
) -> Any:
    """Commit the marker, call Telegram once, then record the outcome.

    ``begin_operation`` failure means the send callback is never called. Send
    failure is recorded as ``unknown`` or a confirmed ``failed`` outcome. A
    completion write failure propagates while the committed ``in_flight`` marker
    remains blocking; the send callback is never called a second time here.
    """
    await ledger.begin_operation(
        operation_id,
        scope_key,
        kind=kind,
        path=path,
        target=target,
    )

    try:
        message = await send()
    except Exception as exc:
        outcome, error_code, failure_stage = classify_telegram_failure(exc)
        if outcome == STATUS_FAILED:
            await ledger.finish_operation(
                operation_id,
                outcome=STATUS_FAILED,
                error_code=error_code,
                failure_stage=failure_stage,
            )
        else:
            await ledger.finish_operation(
                operation_id,
                outcome=STATUS_UNKNOWN,
                error_code=error_code,
                event_id=telegram_event_id(operation_id, error_code),
                failure_stage=failure_stage,
            )
        raise

    if message is None:
        error_code = "TelegramSendSuppressed"
        await ledger.finish_operation(
            operation_id,
            outcome=STATUS_UNKNOWN,
            error_code=error_code,
            event_id=telegram_event_id(operation_id, error_code),
            failure_stage=AMBIGUOUS_OUTCOME_FAILURE_STAGE,
        )
        raise OperationLedgerError(
            f"Telegram send for operation {operation_id!r} returned no message; "
            "the operation is recorded as unknown"
        )

    await ledger.finish_operation(
        operation_id,
        outcome=STATUS_PUBLISHED,
        result_ref=telegram_result_ref(target, message.message_id),
    )
    return message
