"""Limited real-Telegraph readback validation (Phase 2T.8B-style).

Creates ONE clearly-labelled test page on a Telegraph account, reads it back via
getPage, canonicalises the readback, and compares its SHA-256 to the prepared
content hash.  No orphan adoption, no production publishing, no flag changes.

Requires TELEGRAPH_ACCESS_TOKEN in the environment.  Without it the script exits
before any network call.  Evidence is written to audit/telegraph_readback_validation.json.

Safety rules:
- The token is never written to evidence or stdout.
- Raw exception text is never written to evidence or stdout.  Only the exception
  type and non-secret attributes (category, status_code, remote_outcome) are kept.
- ``create_page`` is called at most once.  There is no retry.  An ambiguous create
  (``remote_outcome == "unknown"``) is reported as ``CREATE_UNKNOWN``.
- Only a safe summary is printed to stdout; the full node diff stays in the file.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# Make `app` importable when run from the project root.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.reports.telegraph_client import TelegraphClient, TelegraphError  # noqa: E402
from app.reports.telegraph_content_hash import (  # noqa: E402
    content_hash_for_version,
    prepare_telegraph_content,
)
from app.reports.telegraph_readback import (  # noqa: E402
    ReadbackFormatError,
    readback_page_snapshot,
    verify_canonical_snapshot,
)

EVIDENCE_PATH = Path("audit/telegraph_readback_validation.json")

# Any page whose title starts with this prefix is a previous probe page.
PROBE_TITLE_PREFIX = "READBACK-VALIDATION-V3-"


def _test_nodes() -> list[dict]:
    """Valid project node shapes only (h4, p, a with attrs.href, b, hr)."""
    return [
        {"tag": "h4", "children": ["عنوان آزمایشی اول READBACK-VALIDATION-V3"]},
        {"tag": "p", "children": ["متن ساده با ایموجی 📡 و unicode: café — naïve"]},
        {
            "tag": "p",
            "children": [
                "پاراگراف با ",
                {"tag": "b", "children": ["متن پررنگ"]},
                " در میانه.",
            ],
        },
        {
            "tag": "p",
            "children": [
                "📡 منبع: ",
                {
                    "tag": "a",
                    "attrs": {"href": "https://example.com/news"},
                    "children": ["مثال"],
                },
            ],
        },
        {
            "tag": "p",
            "children": [
                "• ",
                {
                    "tag": "a",
                    "attrs": {"href": "https://example.com/topic"},
                    "children": [{"tag": "b", "children": ["موضوع لینک‌دار"]}],
                },
                " — ۳ خبر",
            ],
        },
        {
            "tag": "p",
            "children": [
                "بخش ",
                {"tag": "b", "children": ["بخش ۱"]},
                " | ",
                {
                    "tag": "a",
                    "attrs": {"href": "https://example.com/part2"},
                    "children": ["بخش ۲"],
                },
                " | ",
                "بخش ۳",
            ],
        },
        {"tag": "hr"},
        {
            "tag": "h4",
            "children": ["عنوان آزمایشی دوم — پایان"],
        },
        {"tag": "p", "children": ["پاراگراف پایانی."]},
    ]


def safe_error(exc: BaseException) -> dict[str, Any]:
    """Return only non-secret, classified error info.  Never the raw message."""
    info: dict[str, Any] = {"type": type(exc).__name__}
    if isinstance(exc, TelegraphError):
        info["category"] = exc.category
        info["status_code"] = exc.status_code
        info["remote_outcome"] = exc.remote_outcome
        info["retryable"] = exc.retryable
    if isinstance(exc, ReadbackFormatError):
        info["readback_status"] = exc.status
        info["reason"] = exc.reason
    return info


def _node_diff(prepared: list, readback: list) -> dict:
    return {
        "prepared_count": len(prepared),
        "readback_count": len(readback),
        "prepared": prepared,
        "readback": readback,
    }


def safe_summary(evidence: dict[str, Any]) -> dict[str, Any]:
    """Return the subset that is safe to print to stdout (no node diff/raw data)."""
    keys = (
        "status",
        "path",
        "url",
        "title",
        "prepared_hash",
        "readback_hash",
        "hashes_equal",
        "verification_status",
        "verification_reason",
        "canonical_ok",
        "error",
        "existing_probe_pages",
        "checked_at",
    )
    return {key: evidence[key] for key in keys if key in evidence}


def _write_evidence(evidence: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(evidence, indent=2, ensure_ascii=False), encoding="utf-8")


def _probe_pages(pages: Any) -> list[dict[str, Any]]:
    """Return non-sensitive identity info for any existing probe page."""
    found: list[dict[str, Any]] = []
    for page in pages or []:
        if not isinstance(page, dict):
            continue
        title = page.get("title")
        if isinstance(title, str) and title.startswith(PROBE_TITLE_PREFIX):
            found.append(
                {
                    "path": str(page.get("path") or ""),
                    "url": str(page.get("url") or ""),
                    "title": title,
                }
            )
    return found


async def validate_with_client(
    client: Any,
    *,
    evidence_path: Path = EVIDENCE_PATH,
    read_existing: bool = False,
) -> tuple[dict[str, Any], int]:
    """Run one validation against ``client``.  Returns ``(evidence, exit_code)``.

    Before any create, it walks the full account page listing (proven complete) and
    refuses to create when a previous probe page exists.  ``create_page`` is called
    at most once.  Never retries.  Never calls edit/delete.
    """
    prepared = prepare_telegraph_content(_test_nodes())
    prepared_wire = prepared.wire_json
    prepared_nodes = prepared.to_nodes()
    v2_pair = content_hash_for_version(prepared_nodes, version=2)
    prepared_hash = v2_pair.value

    title = f"{PROBE_TITLE_PREFIX}{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}"

    # Pre-flight: full, proven page listing.  A failed or unproven listing blocks
    # create instead of guessing that no probe page exists.
    try:
        pages, complete = await client.list_pages_until_end()
    except Exception as exc:  # noqa: BLE001 - report, never crash, never retry
        evidence = {
            "status": "CHECK_UNKNOWN",
            "error": safe_error(exc),
            "prepared_hash": prepared_hash,
            "title": title,
            "checked_at": datetime.now(UTC).isoformat(),
        }
        _write_evidence(evidence, evidence_path)
        return evidence, 1

    if not complete:
        evidence = {
            "status": "CHECK_UNKNOWN",
            "error": {"type": "ListingIncomplete", "reason": "listing_not_proven"},
            "prepared_hash": prepared_hash,
            "title": title,
            "checked_at": datetime.now(UTC).isoformat(),
        }
        _write_evidence(evidence, evidence_path)
        return evidence, 1

    existing = _probe_pages(pages)
    if existing and not read_existing:
        evidence = {
            "status": "ALREADY_EXISTS",
            "existing_probe_pages": existing,
            "prepared_hash": prepared_hash,
            "title": title,
            "checked_at": datetime.now(UTC).isoformat(),
        }
        _write_evidence(evidence, evidence_path)
        return evidence, 1

    if read_existing:
        if not existing:
            evidence = {
                "status": "NO_EXISTING_PROBE",
                "prepared_hash": prepared_hash,
                "title": title,
                "checked_at": datetime.now(UTC).isoformat(),
            }
            _write_evidence(evidence, evidence_path)
            return evidence, 1
        chosen = existing[0]
        path = chosen["path"]
        url = chosen["url"]
        title = chosen["title"]

        try:
            full = await client.get_page(path, return_content=True)
        except Exception as exc:  # noqa: BLE001 - report, never crash, never retry
            evidence = {
                "status": "GETPAGE_FAILED",
                "path": path,
                "url": url,
                "title": title,
                "error": safe_error(exc),
                "prepared_hash": prepared_hash,
                "checked_at": datetime.now(UTC).isoformat(),
            }
            _write_evidence(evidence, evidence_path)
            return evidence, 1

        parsed = None
        readback_hash = None
        verification = None
        canonical_ok = True
        canonical_error = None
        try:
            parsed = readback_page_snapshot(full, expected_path=path)
            verification = verify_canonical_snapshot(parsed, v2_pair)
            readback_hash = verification.observed_hash if verification is not None else None
        except Exception as exc:  # noqa: BLE001 - report, never crash
            canonical_ok = False
            canonical_error = safe_error(exc)

        node_diff = None
        if canonical_ok and parsed is not None:
            prepared_nodes = json.loads(prepared_wire)
            if parsed != prepared_nodes:
                node_diff = _node_diff(prepared_nodes, parsed)

        matched = canonical_ok and verification is not None and verification.status == "VERIFIED_MATCH"
        evidence = {
            "status": "VALIDATED" if matched else "MISMATCH",
            "path": path,
            "url": url,
            "title": title,
            "prepared_hash": prepared_hash,
            "readback_hash": readback_hash,
            "hashes_equal": prepared_hash == readback_hash,
            "verification_status": verification.status if verification is not None else None,
            "verification_reason": verification.reason if verification is not None else None,
            "canonical_ok": canonical_ok,
            "canonical_error": canonical_error,
            "node_diff": node_diff,
            "read_existing": True,
            "checked_at": datetime.now(UTC).isoformat(),
        }
        _write_evidence(evidence, evidence_path)
        return evidence, 0 if matched else 1

    try:
        page = await client.create_page(title=title, content=prepared)
    except Exception as exc:  # noqa: BLE001 - report, never crash, never retry
        info = safe_error(exc)
        status = "CREATE_UNKNOWN" if info.get("remote_outcome") == "unknown" else "CREATE_FAILED"
        evidence = {
            "status": status,
            "error": info,
            "prepared_hash": prepared_hash,
            "title": title,
            "checked_at": datetime.now(UTC).isoformat(),
        }
        _write_evidence(evidence, evidence_path)
        return evidence, 1

    path = page.path
    url = page.url

    try:
        full = await client.get_page(path, return_content=True)
    except Exception as exc:  # noqa: BLE001 - report, never crash, never retry
        evidence = {
            "status": "GETPAGE_FAILED",
            "path": path,
            "url": url,
            "title": title,
            "error": safe_error(exc),
            "prepared_hash": prepared_hash,
            "checked_at": datetime.now(UTC).isoformat(),
        }
        _write_evidence(evidence, evidence_path)
        return evidence, 1

    parsed = None
    readback_hash = None
    verification = None
    canonical_ok = True
    canonical_error = None
    try:
        parsed = readback_page_snapshot(full, expected_path=path)
        verification = verify_canonical_snapshot(parsed, v2_pair)
        readback_hash = verification.observed_hash if verification is not None else None
    except Exception as exc:  # noqa: BLE001 - report, never crash
        canonical_ok = False
        canonical_error = safe_error(exc)

    node_diff = None
    if canonical_ok and parsed is not None:
        prepared_nodes = json.loads(prepared_wire)
        if parsed != prepared_nodes:
            node_diff = _node_diff(prepared_nodes, parsed)

    matched = canonical_ok and verification is not None and verification.status == "VERIFIED_MATCH"
    evidence = {
        "status": "VALIDATED" if matched else "MISMATCH",
        "path": path,
        "url": url,
        "title": title,
        "prepared_hash": prepared_hash,
        "readback_hash": readback_hash,
        "hashes_equal": prepared_hash == readback_hash,
        "verification_status": verification.status if verification is not None else None,
        "verification_reason": verification.reason if verification is not None else None,
        "canonical_ok": canonical_ok,
        "canonical_error": canonical_error,
        "node_diff": node_diff,
        "checked_at": datetime.now(UTC).isoformat(),
    }
    _write_evidence(evidence, evidence_path)
    return evidence, 0 if matched else 1


def _parse_args(argv: list[str] | None = None) -> Any:
    import argparse

    parser = argparse.ArgumentParser(description="Validate Telegraph readback")
    parser.add_argument(
        "--read-existing",
        action="store_true",
        help="Read an existing probe page instead of creating a new one.",
    )
    return parser.parse_args(argv)


async def main(
    *,
    client_factory: Any = None,
    evidence_path: Path = EVIDENCE_PATH,
    env: dict[str, str] | None = None,
    read_existing: bool = False,
) -> int:
    source = env if env is not None else os.environ
    if source.get("READBACK_READ_EXISTING", "").strip().lower() in {"1", "true", "yes"}:
        read_existing = True
    token = (source.get("TELEGRAPH_ACCESS_TOKEN") or "").strip()
    if not token:
        print("ERROR: TELEGRAPH_ACCESS_TOKEN is not set. No network call made.")
        return 2

    if client_factory is None:
        client = TelegraphClient(access_token=token, allow_account_creation=False)
    else:
        client = client_factory(token)

    evidence, code = await validate_with_client(
        client, evidence_path=evidence_path, read_existing=read_existing
    )
    print(json.dumps(safe_summary(evidence), indent=2, ensure_ascii=False))
    return code


if __name__ == "__main__":
    args = _parse_args()
    raise SystemExit(asyncio.run(main(read_existing=args.read_existing)))
