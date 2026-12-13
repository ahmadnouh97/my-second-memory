"""Index article text for items saved before chunking, or re-index everything.

    python scripts/backfill_chunks.py            # only items without chunks
    python scripts/backfill_chunks.py --rebuild  # after changing CHUNK_SIZE/OVERLAP
    python scripts/backfill_chunks.py --fetch    # also download missing article text

Safe to re-run. Calls the embedding API.
"""
import argparse
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import exists, select  # noqa: E402

from app.database import AsyncSessionLocal, engine  # noqa: E402
from app.models.item import Item  # noqa: E402
from app.models.item_chunk import ItemChunk  # noqa: E402
from app.repositories.item_repository import ItemRepository  # noqa: E402
from app.services.indexing_service import build_chunks  # noqa: E402
from app.services.metadata_extractor import extract_metadata  # noqa: E402


async def backfill(rebuild: bool, fetch: bool) -> int:
    indexed = failed = 0
    async with AsyncSessionLocal() as db:
        repo = ItemRepository(db)
        query = select(Item.id, Item.user_id).order_by(Item.created_at)
        if not rebuild:
            query = query.where(~exists().where(ItemChunk.item_id == Item.id))
        for item_id, user_id in (await db.execute(query)).all():
            item = await repo.get_by_id(item_id, user_id)
            if not item.content and fetch and item.content_type == "other":
                item.content = (await asyncio.to_thread(extract_metadata, item.url)).content
                await db.commit()
            if not item.content:
                continue
            chunks = await build_chunks(item.title, item.content)
            if chunks is None:
                failed += 1
                continue
            await repo.replace_chunks(item_id, user_id, chunks)
            indexed += 1
    await engine.dispose()
    print(f"Indexed {indexed} item(s); {failed} failed and can be retried.")
    return 1 if failed else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rebuild", action="store_true")
    parser.add_argument("--fetch", action="store_true")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(backfill(args.rebuild, args.fetch)))
