"""Drop the IVFFlat index on items.embedding so vector search is exact

Revision ID: 007
Revises: 006
Create Date: 2026-12-13 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op

revision: str = "007"
down_revision: Union[str, None] = "006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # The index (100 lists, built on an empty table, searched with one probe)
    # silently dropped matching rows. No HNSW replacement: searches filter by
    # owner, an approximate index applies that filter after the neighbour scan
    # and can still return too few rows. An exact scan is complete and fast at
    # personal-library size (same choice as item_chunks in 006).
    op.execute("DROP INDEX IF EXISTS items_embedding_idx")


def downgrade() -> None:
    # Restores the 006 schema, including its incomplete search results.
    op.execute(
        "CREATE INDEX items_embedding_idx ON items "
        "USING ivfflat (embedding vector_cosine_ops) WITH (lists = 100)"
    )
