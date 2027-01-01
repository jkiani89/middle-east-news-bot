"""Read-only verification of V1 and V2 content hashes against Telegraph pages.

This script never writes to the database.  It uses the read-only audit DSN and a
read-only transaction.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import ssl
import sys
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import _query_param, _without_query_param, build_asyncpg_ssl_context
from app.reports.telegraph_client import TelegraphClient
from app.reports.v1_readonly_verification import verify_slot_readonly


def _refuse_non_readonly_dsn(dsn: str) -> None:
    if urlparse(dsn).username != "audit_ro":
        raise SystemExit("read-only verifier requires the audit_ro database user")


async def _run(report_date: date, slot_hour: int, output: Path) -> int:
    dsn = os.getenv("AUDIT_DATABASE_URL")
    if not dsn:
        raise SystemExit("AUDIT_DATABASE_URL is required")
    _refuse_non_readonly_dsn(dsn)

    async_url = dsn
    if async_url.startswith("postgres://"):
        async_url = async_url.replace("postgres://", "postgresql+asyncpg://", 1)
    elif async_url.startswith("postgresql://"):
        async_url = async_url.replace("postgresql://", "postgresql+asyncpg://", 1)
    async_url = _without_query_param(async_url, "sslmode")
    async_url = _without_query_param(async_url, "sslrootcert")

    sslmode = _query_param(dsn, "sslmode") or "require"
    cafile = os.getenv("POSTGRES_SSLROOTCERT") or _query_param(dsn, "sslrootcert")
    if not cafile:
        default_ca = Path(__file__).resolve().parent.parent / "g5_handoff" / "aiven-ca.pem"
        if default_ca.is_file():
            cafile = str(default_ca)
    if not cafile:
        raise SystemExit("read-only verifier requires a CA certificate for TLS verification")

    # The server certificate SAN includes the database hostname, so verify both
    # the chain and the hostname.
    if sslmode == "require":
        sslmode = "verify-full"

    ssl_context = build_asyncpg_ssl_context(sslmode, cafile)
    if ssl_context is None or ssl_context.verify_mode != ssl.CERT_REQUIRED:
        raise SystemExit("read-only verifier requires certificate verification")

    engine = create_async_engine(
        async_url,
        connect_args={
            "ssl": ssl_context,
            "server_settings": {"default_transaction_read_only": "on"},
        },
    )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    client = TelegraphClient(allow_account_creation=False)

    async with factory() as session:
        result = await verify_slot_readonly(session, client, report_date, slot_hour)

    await engine.dispose()

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"counts": result["counts"], "output": str(output)}, ensure_ascii=False))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report-date", default="2026-12-20")
    parser.add_argument("--slot-hour", type=int, default=20)
    parser.add_argument("--output", type=Path, default=Path("audit/v1_readonly_verification.json"))
    args = parser.parse_args()
    return asyncio.run(_run(date.fromisoformat(args.report_date), args.slot_hour, args.output))


if __name__ == "__main__":
    raise SystemExit(main())
