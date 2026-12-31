"""add publication_operations ledger

Revision ID: e3f4a5b6c7d8
Revises: a8b9c0d1e2f3
Create Date: 2026-12-31 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "e3f4a5b6c7d8"
down_revision: Union[str, Sequence[str], None] = "a8b9c0d1e2f3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "publication_operations",
        sa.Column("operation_id", sa.String(length=255), nullable=False),
        sa.Column("scope_key", sa.String(length=255), nullable=False),
        sa.Column("kind", sa.String(length=64), nullable=False),
        sa.Column("path", sa.String(length=255), nullable=False),
        sa.Column("target", sa.String(length=255), nullable=False),
        sa.Column("incident_id", sa.String(length=128), nullable=True),
        sa.Column("gate_epoch", sa.Integer(), nullable=True),
        sa.Column("expected_content_hash", sa.String(length=80), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("result_ref", sa.Text(), nullable=True),
        sa.Column("error_code", sa.String(length=100), nullable=True),
        sa.Column("event_id", sa.String(length=128), nullable=True),
        sa.Column("failure_stage", sa.String(length=64), nullable=True),
        sa.Column("resolved_by", sa.String(length=128), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolution_evidence", sa.Text(), nullable=True),
        sa.Column("resolution_classification", sa.String(length=40), nullable=True),
        sa.CheckConstraint(
            "status IN ('in_flight', 'published', 'unknown', 'failed')",
            name="ck_publication_operations_status",
        ),
        sa.CheckConstraint(
            "resolution_classification IS NULL OR resolution_classification IN "
            "('acknowledged_ambiguity', 'verified_non_publication', "
            "'duplicate_risk_accepted', 'verified_publication')",
            name="ck_publication_operations_resolution_classification",
        ),
        sa.CheckConstraint(
            "resolution_classification IS NULL OR ("
            "resolved_by IS NOT NULL AND resolved_at IS NOT NULL "
            "AND resolution_evidence IS NOT NULL AND ("
            "(resolution_classification = 'verified_non_publication' "
            "AND status = 'failed') OR "
            "(resolution_classification IN ('acknowledged_ambiguity', "
            "'duplicate_risk_accepted') AND status = 'unknown') OR "
            "(resolution_classification = 'verified_publication' "
            "AND status = 'published' AND result_ref IS NOT NULL)"
            "))",
            name="ck_publication_operations_resolution_consistency",
        ),
        sa.CheckConstraint(
            "expected_content_hash IS NULL OR "
            "expected_content_hash ~ '^sha256:[0-9a-f]{64}$'",
            name="ck_publication_operations_expected_content_hash",
        ),
        sa.PrimaryKeyConstraint("operation_id", name="pk_publication_operations"),
    )
    op.create_index(
        "ix_publication_operations_scope_key",
        "publication_operations",
        ["scope_key"],
        unique=False,
    )
    op.create_index(
        "ix_publication_operations_scope_status",
        "publication_operations",
        ["scope_key", "status"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_publication_operations_scope_status", table_name="publication_operations")
    op.drop_index("ix_publication_operations_scope_key", table_name="publication_operations")
    op.drop_table("publication_operations")
