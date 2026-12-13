"""Add item_chunks for passage-level retrieval of article text

Revision ID: 006
Revises: 005
Create Date: 2026-12-13 00:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects.postgresql import UUID

revision: str = "006"
down_revision: Union[str, None] = "005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # No approximate (ivfflat/HNSW) index on purpose: searches filter by owner
    # first, and an exact scan is accurate and fast at personal-library size.
    op.create_table(
        "item_chunks",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("item_id", UUID(as_uuid=True), sa.ForeignKey("items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("chunk_index", sa.Integer, nullable=False),
        sa.Column("heading", sa.Text, nullable=True),
        sa.Column("content", sa.Text, nullable=False),
        sa.Column("embedding", Vector(768), nullable=False),
        sa.UniqueConstraint("item_id", "chunk_index", name="item_chunks_item_index_key"),
    )


def downgrade() -> None:
    op.drop_table("item_chunks")
