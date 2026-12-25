"""reconcile publication_operations resolution constraints

Revision ID: df1732d3cc85
Revises: d2e3f4a5b6c7
Create Date: 2026-12-25 00:00:00.000000

"""

from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "df1732d3cc85"
down_revision: Union[str, Sequence[str], None] = "d2e3f4a5b6c7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "publication_operations"
_SCHEMA = "public"
_CLASSIFICATION = "ck_publication_operations_resolution_classification"
_CONSISTENCY = "ck_publication_operations_resolution_consistency"
_STATUS = "ck_publication_operations_status"

_EXPECTED_COLUMNS = frozenset(
    {
        "operation_id",
        "scope_key",
        "kind",
        "path",
        "target",
        "incident_id",
        "gate_epoch",
        "status",
        "started_at",
        "updated_at",
        "result_ref",
        "error_code",
        "event_id",
        "failure_stage",
        "resolved_by",
        "resolved_at",
        "resolution_evidence",
        "resolution_classification",
    }
)

_REQUIRED_TOKENS = ("acknowledged_ambiguity", "verified_non_publication", "duplicate_risk_accepted")


def _normalize(value: str) -> str:
    return " ".join(value.split())


def _table_exists(conn) -> bool:
    return conn.execute(
        sa.text("SELECT to_regclass(:name)"), {"name": f"{_SCHEMA}.{_TABLE}"}
    ).scalar() is not None


def _columns(conn) -> set:
    rows = conn.execute(
        sa.text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = :schema AND table_name = :table"
        ),
        {"schema": _SCHEMA, "table": _TABLE},
    ).fetchall()
    return {row[0] for row in rows}


def _constraints(conn) -> dict:
    rows = conn.execute(
        sa.text(
            "SELECT c.conname, pg_get_constraintdef(c.oid) "
            "FROM pg_constraint c "
            "JOIN pg_class t ON t.oid = c.conrelid "
            "JOIN pg_namespace n ON n.oid = t.relnamespace "
            "WHERE n.nspname = :schema AND t.relname = :table"
        ),
        {"schema": _SCHEMA, "table": _TABLE},
    ).fetchall()
    result = {}
    for name, definition in rows:
        if name in result:
            raise RuntimeError(f"Duplicate constraint name detected: {name}")
        result[name] = _normalize(definition)
    return result


def _has_primary_key(conn) -> bool:
    count = conn.execute(
        sa.text(
            "SELECT count(*) FROM pg_constraint c "
            "JOIN pg_class t ON t.oid = c.conrelid "
            "JOIN pg_namespace n ON n.oid = t.relnamespace "
            "WHERE n.nspname = :schema AND t.relname = :table AND c.contype = 'p'"
        ),
        {"schema": _SCHEMA, "table": _TABLE},
    ).scalar()
    return bool(count)


def _verify_schema(conn) -> dict:
    if not _table_exists(conn):
        raise RuntimeError(f"Required table {_SCHEMA}.{_TABLE} is missing")
    columns = _columns(conn)
    missing = _EXPECTED_COLUMNS - columns
    if missing:
        raise RuntimeError(
            f"Required columns missing from {_TABLE}: {sorted(missing)}"
        )
    constraints = _constraints(conn)
    for required in (_CLASSIFICATION, _CONSISTENCY, _STATUS):
        if required not in constraints:
            raise RuntimeError(f"Required constraint is missing: {required}")
    if not _has_primary_key(conn):
        raise RuntimeError(f"Primary key is missing on {_TABLE}")
    return constraints


def _classify(constraints: dict) -> str:
    classification_def = constraints[_CLASSIFICATION]
    consistency_def = constraints[_CONSISTENCY]
    status_def = constraints[_STATUS]

    for token in _REQUIRED_TOKENS:
        if token not in classification_def:
            raise RuntimeError(
                f"Classification constraint missing expected token: {token}"
            )
        if token not in consistency_def:
            raise RuntimeError(
                f"Consistency constraint missing expected token: {token}"
            )
    for token in ("status", "result_ref", "resolved_by", "resolved_at", "resolution_evidence"):
        if token not in consistency_def:
            raise RuntimeError(
                f"Consistency constraint missing expected token: {token}"
            )
    for token in ("in_flight", "published", "unknown", "failed"):
        if token not in status_def:
            raise RuntimeError(f"Status constraint missing expected token: {token}")

    classification_has = "verified_publication" in classification_def
    consistency_has = "verified_publication" in consistency_def

    if classification_has != consistency_has:
        raise RuntimeError(
            "Mixed constraint state: classification and consistency disagree "
            "on verified_publication"
        )

    if not classification_has and not consistency_has:
        if "published" in consistency_def:
            raise RuntimeError("Unexpected consistency constraint definition")
        return "old"

    if classification_has and consistency_has:
        if "published" not in consistency_def:
            raise RuntimeError(
                "Current consistency constraint missing the published branch"
            )
        return "current"

    raise RuntimeError("Unable to classify publication_operations constraints")


_TARGET_CLASSIFICATION_SQL = (
    "resolution_classification IS NULL OR resolution_classification IN "
    "('acknowledged_ambiguity', 'verified_non_publication', "
    "'duplicate_risk_accepted', 'verified_publication')"
)

_TARGET_CONSISTENCY_SQL = (
    "resolution_classification IS NULL OR ("
    "resolved_by IS NOT NULL AND resolved_at IS NOT NULL "
    "AND resolution_evidence IS NOT NULL AND ("
    "(resolution_classification = 'verified_non_publication' "
    "AND status = 'failed') OR "
    "(resolution_classification IN ('acknowledged_ambiguity', "
    "'duplicate_risk_accepted') AND status = 'unknown') OR "
    "(resolution_classification = 'verified_publication' "
    "AND status = 'published' AND result_ref IS NOT NULL)"
    "))"
)


def upgrade() -> None:
    if context.is_offline_mode():
        raise RuntimeError(
            "This revision requires a live PostgreSQL connection for catalog "
            "verification and cannot run in offline mode."
        )

    conn = op.get_bind()
    constraints = _verify_schema(conn)
    state = _classify(constraints)

    if state == "current":
        return

    op.execute(sa.text("SET LOCAL lock_timeout = '5s'"))
    op.execute(
        sa.text(
            f"ALTER TABLE {_SCHEMA}.{_TABLE} "
            f"DROP CONSTRAINT {_CLASSIFICATION}"
        )
    )
    op.execute(
        sa.text(
            f"ALTER TABLE {_SCHEMA}.{_TABLE} "
            f"DROP CONSTRAINT {_CONSISTENCY}"
        )
    )
    op.execute(
        sa.text(
            f"ALTER TABLE {_SCHEMA}.{_TABLE} "
            f"ADD CONSTRAINT {_CLASSIFICATION} "
            f"CHECK ({_TARGET_CLASSIFICATION_SQL})"
        )
    )
    op.execute(
        sa.text(
            f"ALTER TABLE {_SCHEMA}.{_TABLE} "
            f"ADD CONSTRAINT {_CONSISTENCY} "
            f"CHECK ({_TARGET_CONSISTENCY_SQL})"
        )
    )


def downgrade() -> None:
    raise NotImplementedError(
        "Revision df1732d3cc85 is forward-only: downgrading would remove "
        "verified_publication support and could invalidate existing rows. "
        "Use a separately approved recovery procedure instead."
    )