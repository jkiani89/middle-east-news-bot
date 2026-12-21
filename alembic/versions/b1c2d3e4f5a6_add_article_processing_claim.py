"""add article processing claim lease and fencing fields

Revision ID: b1c2d3e4f5a6
Revises: a8b9c0d1e2f3
Create Date: 2026-12-21 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "b1c2d3e4f5a6"
down_revision: Union[str, Sequence[str], None] = "a8b9c0d1e2f3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "articles",
        sa.Column("processing_claim_token", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "articles",
        sa.Column("processing_claimed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "articles",
        sa.Column("processing_lease_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "articles",
        sa.Column(
            "processing_generation",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
    )
    op.add_column(
        "articles",
        sa.Column("processing_worker_id", sa.String(length=128), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("articles", "processing_worker_id")
    op.drop_column("articles", "processing_generation")
    op.drop_column("articles", "processing_lease_expires_at")
    op.drop_column("articles", "processing_claimed_at")
    op.drop_column("articles", "processing_claim_token")
