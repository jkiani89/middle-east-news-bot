"""Lightweight, fail-safe admin alerting for the batch pipeline.

This module never raises: every database or Telegram failure is logged and
swallowed so an alert can never break a scheduled run or leave a connection open.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import func, select

from app.config import settings
from app.database.connection import SessionLocal
from app.database.models import Article, JobLog
from app.publication_integration import (
    PublicationLedgerAdapter,
    admin_alert_scope_key,
    ensure_scope_clear,
    execute_ledgered_telegram_send,
    existing_published_entry,
    make_ledger_key,
    stable_fragment,
    validate_attempt,
)

logger = logging.getLogger(__name__)

ALERT_COOLDOWN_HOURS = 3
QUEUE_BACKLOG_THRESHOLD = 80
SLOW_RUN_THRESHOLD_SECONDS = 1500
TELEGRAM_TIMEOUT_SECONDS = 5.0
ADMIN_ALERT_JOB_NAME = "admin_alert"
HOURLY_JOB_NAME = "hourly_collection"


def _utc_now(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(UTC)
    if now.tzinfo is None:
        return now.replace(tzinfo=UTC)
    return now


def classify_alerts(
    status: str | None,
    collected_count: int | None,
    duration_seconds: float | None,
) -> list[str]:
    """Return the list of alert types triggered by the current run state."""
    alerts: list[str] = []
    if status in {"stopped_unavailable", "failed"}:
        alerts.append(str(status))
    if isinstance(collected_count, int) and collected_count > QUEUE_BACKLOG_THRESHOLD:
        alerts.append("queue_backlog")
    if isinstance(duration_seconds, (int, float)) and duration_seconds > SLOW_RUN_THRESHOLD_SECONDS:
        alerts.append("slow_run")
    return alerts


def should_send_alert(
    status: str | None,
    collected_count: int | None,
    duration_seconds: float | None,
    *,
    recent_alert: bool = False,
) -> bool:
    """Convenience predicate used by simpler callers/tests."""
    return bool(classify_alerts(status, collected_count, duration_seconds)) and not recent_alert


def format_admin_alert(
    alert_type: str,
    collected_count: int | None,
    duration_seconds: float | None,
    now: datetime | None = None,
) -> str:
    """Build the short, structured Telegram message (HTML)."""
    now_utc = _utc_now(now)
    tehran = now_utc.astimezone(ZoneInfo(settings.timezone))
    collected = 0 if collected_count is None else int(collected_count)
    duration = 0.0 if duration_seconds is None else float(duration_seconds)
    return (
        f"⚠️ <b>Pipeline alert: {alert_type}</b>\n"
        f"Collected queue: {collected}\n"
        f"Run duration: {duration / 60.0:.1f} min\n"
        f"Time (Tehran): {tehran.strftime('%Y-%m-%d %H:%M')}"
    )


async def _post_telegram_message(text: str, chat_id: str) -> Any:
    """Direct Telegram HTTP call used only inside the Ledgered alert sender."""
    token = settings.telegram_bot_token
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    async with httpx.AsyncClient(timeout=TELEGRAM_TIMEOUT_SECONDS) as client:
        response = await asyncio.wait_for(
            client.post(url, json={"chat_id": chat_id, "text": text, "parse_mode": "HTML"}),
            timeout=TELEGRAM_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        payload = response.json()
    result = (payload or {}).get("result") or {}
    message_id = result.get("message_id")
    if isinstance(message_id, bool) or not isinstance(message_id, int):
        raise RuntimeError("Telegram sendMessage response did not include message_id")
    return SimpleNamespace(message_id=message_id)


async def _send_ledgered_alert(
    text: str,
    *,
    alert_type: str,
    event_id: str,
    target: str,
    ledger: Any,
    attempt: int,
    send: Callable[[str], Awaitable[Any]],
) -> Any:
    validate_attempt(attempt)
    scope_key = admin_alert_scope_key(alert_type, event_id, target)
    operation_id = make_ledger_key(scope_key, "message")
    existing = await existing_published_entry(
        ledger, operation_id, entry_type="admin_alert"
    )
    if existing is not None:
        return SimpleNamespace(message_id=existing["message_id"])
    return await execute_ledgered_telegram_send(
        ledger=ledger,
        operation_id=operation_id,
        scope_key=scope_key,
        kind="telegram_admin_alert",
        path="telegram:http_send_message",
        target=target,
        send=lambda: send(text),
    )


async def _send_telegram_message(
    text: str,
    *,
    alert_type: str = "admin_alert",
    event_id: str | None = None,
    target: str | int | None = None,
    ledger: Any = None,
    attempt: int = 1,
) -> Any:
    """Send one admin alert message with a committed Ledger marker and 5s ceiling."""
    token = settings.telegram_bot_token
    chat_id = str(target or settings.telegram_admin_chat_id or "")
    if not token or not chat_id:
        logger.warning("Admin alert skipped: Telegram bot token or admin chat id is not configured.")
        return None
    if event_id is None or not str(event_id).strip():
        logger.error("Admin alert skipped: no stable event identity was provided.")
        return None
    validate_attempt(attempt)
    ledger = ledger if ledger is not None else PublicationLedgerAdapter()
    await ensure_scope_clear(
        ledger, admin_alert_scope_key(alert_type, str(event_id), chat_id)
    )
    return await _send_ledgered_alert(
        text,
        alert_type=alert_type,
        event_id=str(event_id),
        target=chat_id,
        ledger=ledger,
        attempt=attempt,
        send=lambda value: _post_telegram_message(value, chat_id),
    )


async def _latest_hourly_job(session: Any) -> JobLog | None:
    result = await session.scalar(
        select(JobLog).where(JobLog.job_name == HOURLY_JOB_NAME).order_by(JobLog.id.desc()).limit(1)
    )
    return result


async def _count_collected(session: Any) -> int:
    value = await session.scalar(select(func.count(Article.id)).where(Article.status == "collected"))
    return int(value or 0)


async def _has_recent_alert(session: Any, alert_type: str, now: datetime) -> bool:
    cutoff = now - timedelta(hours=ALERT_COOLDOWN_HOURS)
    row = await session.scalar(
        select(JobLog.id)
        .where(
            JobLog.job_name == ADMIN_ALERT_JOB_NAME,
            JobLog.status == alert_type,
            JobLog.started_at >= cutoff,
        )
        .limit(1)
    )
    return row is not None


async def _record_alert(
    session: Any,
    alert_type: str,
    now: datetime,
    collected_count: int,
    duration_seconds: float,
) -> None:
    log = JobLog(
        job_name=ADMIN_ALERT_JOB_NAME,
        status=alert_type,
        started_at=now,
        finished_at=now,
        processed_count=collected_count,
        error_message=f"duration={duration_seconds:.0f}s",
    )
    session.add(log)
    await session.commit()


async def maybe_send_admin_alert(
    status: str | None = None,
    collected_count: int | None = None,
    duration_seconds: float | None = None,
    *,
    now: datetime | None = None,
    session: Any = None,
    session_factory: Any = None,
    send_func: Callable[[str], Awaitable[Any]] | None = None,
    recent_alert_exists: bool | None = None,
    event_id: str | int | None = None,
    ledger: Any = None,
    attempt: int = 1,
) -> list[str]:
    """Evaluate alert conditions and send admin Telegram alerts (fail-safe).

    Returns the list of alert types that were actually sent.
    """
    now_utc = _utc_now(now)
    sent: list[str] = []
    owns_session = False
    active_session = session

    try:
        if active_session is None:
            factory = session_factory
            if factory is None:
                factory = SessionLocal
            active_session = factory()
            owns_session = True

        latest = None
        # Resolve missing state from the database when the caller did not provide it.
        if status is None or collected_count is None or duration_seconds is None:
            latest = await _latest_hourly_job(active_session)
            if latest is not None:
                if status is None:
                    status = latest.status
                if duration_seconds is None and latest.started_at and latest.finished_at:
                    duration_seconds = (latest.finished_at - latest.started_at).total_seconds()
            if collected_count is None:
                collected_count = await _count_collected(active_session)

        alert_types = classify_alerts(status, collected_count, duration_seconds)
        if not alert_types:
            return sent

        if event_id is not None and str(event_id).strip():
            resolved_event_id = str(event_id)
        elif latest is not None and getattr(latest, "id", None) is not None:
            resolved_event_id = f"hourly_job:{latest.id}"
        else:
            duration_key = (
                f"{float(duration_seconds):.3f}"
                if duration_seconds is not None
                else "none"
            )
            resolved_event_id = (
                f"state:{stable_fragment(status)}:{collected_count}:{duration_key}"
            )

        ledger = ledger if ledger is not None else PublicationLedgerAdapter()
        target = str(settings.telegram_admin_chat_id or "")

        for alert_type in alert_types:
            if recent_alert_exists is True:
                continue
            if recent_alert_exists is None and active_session is not None:
                try:
                    if await _has_recent_alert(active_session, alert_type, now_utc):
                        continue
                except Exception:  # noqa: BLE001 - cooldown lookup must not break alerts
                    logger.exception("Admin alert cooldown lookup failed; continuing.")

            text = format_admin_alert(alert_type, collected_count, duration_seconds, now_utc)
            try:
                if send_func is None:
                    result = await _send_telegram_message(
                        text,
                        alert_type=alert_type,
                        event_id=resolved_event_id,
                        target=target,
                        ledger=ledger,
                        attempt=attempt,
                    )
                else:
                    async def _custom_send(value: str, _send_func=send_func) -> Any:
                        response = await asyncio.wait_for(
                            _send_func(value), timeout=TELEGRAM_TIMEOUT_SECONDS
                        )
                        message_id = getattr(response, "message_id", None)
                        if isinstance(message_id, bool) or not isinstance(message_id, int):
                            raise RuntimeError(
                                "admin alert sender returned no valid message_id"
                            )
                        return SimpleNamespace(message_id=message_id)

                    result = await _send_ledgered_alert(
                        text,
                        alert_type=alert_type,
                        event_id=resolved_event_id,
                        target=target,
                        ledger=ledger,
                        attempt=attempt,
                        send=_custom_send,
                    )
                if result is None:
                    logger.warning("Admin alert not sent; continuing.")
                    continue
            except Exception:  # noqa: BLE001 - a failed alert must never break a run
                logger.exception("Admin alert delivery failed; continuing.")
                continue

            sent.append(alert_type)

            if active_session is not None:
                try:
                    await _record_alert(active_session, alert_type, now_utc, int(collected_count or 0), float(duration_seconds or 0.0))
                except Exception:  # noqa: BLE001 - recording cooldown must not break alerts
                    logger.exception("Admin alert cooldown record failed; continuing.")

        return sent
    except Exception:  # noqa: BLE001 - whole check is fail-safe
        logger.exception("Admin alert check failed; continuing.")
        return sent
    finally:
        if owns_session and active_session is not None:
            try:
                await active_session.close()
            except Exception:  # noqa: BLE001
                logger.exception("Failed to close admin alert session.")


# Backwards/alternative names that tests or callers may use.
send_admin_alert = maybe_send_admin_alert
send_admin_alert_if_needed = maybe_send_admin_alert
maybe_send_pipeline_alert = maybe_send_admin_alert
check_and_send_alert = maybe_send_admin_alert
check_and_send_admin_alert = maybe_send_admin_alert
run_admin_alert_check = maybe_send_admin_alert
admin_alert_check = maybe_send_admin_alert
pipeline_admin_alert = maybe_send_admin_alert
