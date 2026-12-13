"""Real SQL against PostgreSQL + pgvector. Skipped unless TEST_DATABASE_URL is set.

The database must be a throwaway one, already at `alembic upgrade head`.
Vectors are hand-made, so no embedding provider is involved.
"""
import asyncio
import os
import random
import uuid

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.models.item import Item
from app.models.item_chunk import ItemChunk
from app.models.user import User
from app.repositories.item_repository import ItemRepository
from app.schemas.item import ItemCreate
from app.services import search_service

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="set TEST_DATABASE_URL to run database tests")


def vector(x, y):
    return [float(x), float(y)] + [0.0] * 766


def chunk(index, x, y, body="passage"):
    return ItemChunk(chunk_index=index, content=body, embedding=vector(x, y))


async def scenario(db, monkeypatch):
    repo = ItemRepository(db)
    me, other = [User(email=f"{uuid.uuid4()}@example.com", password_hash="x") for _ in range(2)]
    db.add_all([me, other])
    await db.commit()

    async def save(user, title, chunks, tags=(), content_type="other", content=None):
        data = ItemCreate(url=f"https://example.com/{title}", title=title, content_type=content_type,
                          tags=list(tags), content=content)
        return await repo.create(data, embedding=vector(0, 1), user_id=user.id, chunks=chunks)

    article = await save(me, "article", [chunk(0, 0, 1), chunk(1, 1, 0)], tags=["rag"],
                         content="The zanzibar protocol is described near the end.")
    bookmark = await save(me, "bookmark", None, content_type="github")
    await save(other, "secret", [chunk(0, 1, 0)], tags=["rag"], content="zanzibar")

    ranked = await repo.chunk_vector_search(vector(1, 0), me.id)
    assert [(item.title, round(score, 3)) for item, score in ranked] == [("article", 1.0)]
    assert await repo.chunk_vector_search(vector(1, 0), me.id, tags=["nope"]) == []
    assert await repo.chunk_vector_search(vector(1, 0), me.id, content_type="github") == []

    async def encode(query):
        return vector(1, 0)

    monkeypatch.setattr(search_service.embedding_service, "encode", encode)
    found = await search_service.hybrid_search(repo, "zanzibar", me.id)
    assert [item.title for item in found] == ["article", "bookmark"]
    filtered = await search_service.hybrid_search(repo, "zanzibar", me.id, content_type="github")
    assert [item.title for item in filtered] == ["bookmark"]

    await repo.replace_chunks(article.id, other.id, [])  # not the owner
    count = select(func.count()).select_from(ItemChunk).where(ItemChunk.item_id == article.id)
    assert await db.scalar(count) == 2
    await repo.replace_chunks(article.id, me.id, [chunk(0, 1, 1)])
    assert await db.scalar(count) == 1
    await repo.delete(article.id, me.id)
    assert await db.scalar(count) == 0  # ON DELETE CASCADE
    assert await repo.get_by_id(bookmark.id, me.id)

    await db.execute(delete(User).where(User.id.in_([me.id, other.id])))
    await db.commit()


def test_chunk_retrieval_filters_ownership_and_cascade(monkeypatch):
    async def run():
        engine = create_async_engine(URL)
        try:
            async with AsyncSession(engine, expire_on_commit=False) as db:
                await scenario(db, monkeypatch)
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_vector_search_returns_all_of_a_users_items():
    rng = random.Random(1)

    def embedding():
        return [rng.gauss(0, 1) for _ in range(768)]

    async def run():
        engine = create_async_engine(URL)
        try:
            async with AsyncSession(engine, expire_on_commit=False) as db:
                repo = ItemRepository(db)
                users = [User(email=f"{uuid.uuid4()}@example.com", password_hash="x") for _ in range(2)]
                db.add_all(users)
                await db.commit()
                ids = [user.id for user in users]
                saved = {user_id: set() for user_id in ids}
                for user_id in ids:
                    for n in range(16):
                        data = ItemCreate(url=f"https://example.com/{n}", title=str(n), content_type="other")
                        item = await repo.create(data, embedding=embedding(), user_id=user_id)
                        saved[user_id].add(item.id)

                # A tiny table gets an exact scan anyway. Push the planner towards an
                # index on the vector column, as it can choose on a larger library.
                for setting in ("enable_seqscan", "enable_bitmapscan", "enable_sort"):
                    await db.execute(text(f"SET {setting} = off"))
                try:
                    for user_id in ids:
                        found = await repo.vector_search(embedding(), user_id)
                        assert {item.id for item, _ in found} == saved[user_id]
                finally:
                    await db.rollback()
                    await db.execute(delete(User).where(User.id.in_(ids)))
                    await db.commit()
        finally:
            await engine.dispose()

    asyncio.run(run())
