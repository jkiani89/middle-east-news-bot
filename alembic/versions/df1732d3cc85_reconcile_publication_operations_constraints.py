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
_PK = "pk_publication_operations"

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

# Normalized (whitespace-collapsed) constraint definitions exactly as PostgreSQL
# reports them via pg_get_constraintdef. Only two complete states are accepted:
# the historical definition (no verified_publication) and the current definition
# (with verified_publication). Any other definition, mixed state, or partial
# definition is rejected.
_OLD_CLASSIFICATION_DEF = (
    "CHECK (((resolution_classification IS NULL) OR "
    "((resolution_classification)::text = ANY ((ARRAY['acknowledged_ambiguity'::character varying, "
    "'verified_non_publication'::character varying, 'duplicate_risk_accepted'::character varying])::text[]))))"
)
_OLD_CONSISTENCY_DEF = (
    "CHECK (((resolution_classification IS NULL) OR "
    "((resolved_by IS NOT NULL) AND (resolved_at IS NOT NULL) AND (resolution_evidence IS NOT NULL) AND "
    "((((resolution_classification)::text = 'verified_non_publication'::text) AND "
    "((status)::text = 'failed'::text)) OR "
    "(((resolution_classification)::text = ANY ((ARRAY['acknowledged_ambiguity'::character varying, "
    "'duplicate_risk_accepted'::character varying])::text[])) AND "
    "((status)::text = 'unknown'::text))))))"
)
_CURRENT_CLASSIFICATION_DEF = (
    "CHECK (((resolution_classification IS NULL) OR "
    "((resolution_classification)::text = ANY ((ARRAY['acknowledged_ambiguity'::character varying, "
    "'verified_non_publication'::character varying, 'duplicate_risk_accepted'::character varying, "
    "'verified_publication'::character varying])::text[]))))"
)
_CURRENT_CONSISTENCY_DEF = (
    "CHECK (((resolution_classification IS NULL) OR "
    "((resolved_by IS NOT NULL) AND (resolved_at IS NOT NULL) AND (resolution_evidence IS NOT NULL) AND "
    "((((resolution_classification)::text = 'verified_non_publication'::text) AND "
    "((status)::text = 'failed'::text)) OR "
    "(((resolution_classification)::text = ANY ((ARRAY['acknowledged_ambiguity'::character varying, "
    "'duplicate_risk_accepted'::character varying])::text[])) AND "
    "((status)::text = 'unknown'::text)) OR "
    "(((resolution_classification)::text = 'verified_publication'::text) AND "
    "((status)::text = 'published'::text) AND (result_ref IS NOT NULL))))))"
)
_STATUS_DEF = (
    "CHECK (((status)::text = ANY ((ARRAY['in_flight'::character varying, 'published'::character varying, "
    "'unknown'::character varying, 'failed'::character varying])::text[])))"
)

_OLD_DEFS = {
    _CLASSIFICATION: _OLD_CLASSIFICATION_DEF,
    _CONSISTENCY: _OLD_CONSISTENCY_DEF,
    _STATUS: _STATUS_DEF,
}

_CURRENT_DEFS = {
    _CLASSIFICATION: _CURRENT_CLASSIFICATION_DEF,
    _CONSISTENCY: _CURRENT_CONSISTENCY_DEF,
    _STATUS: _STATUS_DEF,
}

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


def _primary_key_ok(conn) -> bool:
    name_row = conn.execute(
        sa.text(
            "SELECT c.conname FROM pg_constraint c "
            "JOIN pg_class t ON t.oid = c.conrelid "
            "JOIN pg_namespace n ON n.oid = t.relnamespace "
            "WHERE n.nspname = :schema AND t.relname = :table AND c.contype = 'p'"
        ),
        {"schema": _SCHEMA, "table": _TABLE},
    ).fetchone()
    if name_row is None or name_row[0] != _PK:
        return False
    col_rows = conn.execute(
        sa.text(
            "SELECT a.attname FROM pg_constraint c "
            "JOIN pg_class t ON t.oid = c.conrelid "
            "JOIN pg_namespace n ON n.oid = t.relnamespace "
            "JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = ANY(c.conkey) "
            "WHERE n.nspname = :schema AND t.relname = :table AND c.contype = 'p'"
        ),
        {"schema": _SCHEMA, "table": _TABLE},
    ).fetchall()
    return {r[0] for r in col_rows} == {"operation_id"}


def _verify_schema(conn) -> dict:
    if not _table_exists(conn):
        raise RuntimeError(f"Required table {_SCHEMA}.{_TABLE} is missing")
    columns = _columns(conn)
    if columns != _EXPECTED_COLUMNS:
        missing = sorted(_EXPECTED_COLUMNS - columns)
        extra = sorted(columns - _EXPECTED_COLUMNS)
        raise RuntimeError(
            f"Column mismatch on {_TABLE}: missing={missing}, extra={extra}"
        )
    constraints = _constraints(conn)
    for required in (_CLASSIFICATION, _CONSISTENCY, _STATUS):
        if required not in constraints:
            raise RuntimeError(f"Required constraint is missing: {required}")
    if not _primary_key_ok(conn):
        raise RuntimeError(
            f"Primary key is missing or does not match {_PK}(operation_id) on {_TABLE}"
        )
    return constraints


def _classify(constraints: dict) -> str:
    if all(constraints.get(k) == _CURRENT_DEFS[k] for k in _CURRENT_DEFS):
        return "current"
    if all(constraints.get(k) == _OLD_DEFS[k] for k in _OLD_DEFS):
        return "old"
    # Neither exact match: report which constraints differ.
    details = []
    for name in (_CLASSIFICATION, _CONSISTENCY, _STATUS):
        actual = constraints.get(name)
        if actual == _CURRENT_DEFS[name]:
            details.append(f"{name}: current")
        elif actual == _OLD_DEFS[name]:
            details.append(f"{name}: old")
        else:
            details.append(f"{name}: unrecognized")
    raise RuntimeError(
        "publication_operations constraints do not match either the exact old or "
        f"exact current definition (mixed or drifted state): {', '.join(details)}"
    )


def upgrade() -> None:
    if context.is_offline_mode():
        raise RuntimeError(
            "This revision requires a live PostgreSQL connection for catalog "
            "verification and cannot run in offline mode."
        )

    conn = op.get_bind()
    # Set lock timeout before acquiring any lock.
    op.execute(sa.text("SET LOCAL lock_timeout = '5s'"))
    # Acquire the table lock before catalog verification so the check and the
    # subsequent DDL run under the same lock, closing the race window.
    op.execute(sa.text(f"LOCK TABLE {_SCHEMA}.{_TABLE} IN ACCESS EXCLUSIVE MODE"))

    constraints = _verify_schema(conn)
    state = _classify(constraints)

    if state == "current":
        return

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
