import asyncio
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from pydantic import ValidationError

from app.config import Settings
from app.errors import RateLimitError
from app.models.item_chunk import ItemChunk
from app.repositories.item_repository import ItemRepository
from app.routers import items
from app.schemas.item import ItemCreate
from app.services import embedding_service as embedding_module
from app.services import indexing_service
from app.services.metadata_extractor import MAX_CONTENT_CHARS, extract_article_body


@pytest.fixture
def encode_documents(monkeypatch):
    mock = AsyncMock(side_effect=lambda texts: [[0.1] * 768 for _ in texts])
    monkeypatch.setattr(indexing_service.embedding_service, "encode_documents", mock)
    return mock


def article(**overrides):
    data = {"url": "https://example.com/a", "title": "Title", "content_type": "other"}
    return ItemCreate(**{**data, **overrides})


def test_chunks_are_embedded_with_title_and_section(encode_documents):
    chunks = asyncio.run(indexing_service.build_chunks("My article", "# Setup\n\nRun it."))
    assert [(c.chunk_index, c.heading, c.content) for c in chunks] == [(0, "Setup", "# Setup\n\nRun it.")]
    assert encode_documents.await_args.args[0] == ["My article > Setup\n\n# Setup\n\nRun it."]


def test_no_text_makes_no_provider_call(encode_documents):
    assert asyncio.run(indexing_service.build_chunks("Title", None)) == []
    encode_documents.assert_not_called()


@pytest.mark.parametrize("error", [RateLimitError(service="embedding"), httpx.ConnectError("down")])
def test_provider_failure_does_not_block_saving(encode_documents, error):
    encode_documents.side_effect = error
    assert asyncio.run(indexing_service.build_chunks("Title", "Body text.")) is None


def test_documents_are_embedded_in_batches(monkeypatch):
    sizes = []

    def embed_content(model, contents, config):
        sizes.append(len(contents))
        assert config.task_type == "RETRIEVAL_DOCUMENT"
        return SimpleNamespace(embeddings=[SimpleNamespace(values=[t]) for t in contents])

    client = SimpleNamespace(models=SimpleNamespace(embed_content=embed_content))
    monkeypatch.setattr(embedding_module.embedding_service, "_client", client)
    texts = [str(i) for i in range(250)]
    vectors = asyncio.run(embedding_module.embedding_service.encode_documents(texts))
    assert sizes == [100, 100, 50]
    assert vectors == [[t] for t in texts]


def test_saving_an_item_stores_its_chunks_in_the_same_commit():
    db = SimpleNamespace(
        add=MagicMock(), add_all=MagicMock(), flush=AsyncMock(), commit=AsyncMock(), refresh=AsyncMock(),
    )

    async def flush():
        db.add.call_args.args[0].id = uuid.UUID(int=7)

    db.flush.side_effect = flush
    chunk = ItemChunk(chunk_index=0, content="c", embedding=[0.0])
    asyncio.run(ItemRepository(db).create(article(), None, uuid.uuid4(), chunks=[chunk]))
    assert chunk.item_id == uuid.UUID(int=7)
    db.commit.assert_awaited_once()


def test_replacing_chunks_requires_ownership():
    result = SimpleNamespace(scalar_one_or_none=lambda: None)
    db = SimpleNamespace(execute=AsyncMock(return_value=result), add_all=MagicMock(), commit=AsyncMock())
    asyncio.run(ItemRepository(db).replace_chunks(uuid.uuid4(), uuid.uuid4(), []))
    db.execute.assert_awaited_once()  # the ownership lookup, then nothing is deleted
    db.commit.assert_not_called()


def test_create_endpoint_indexes_the_article_body(monkeypatch, encode_documents):
    monkeypatch.setattr(items.embedding_service, "encode_for_item", AsyncMock(return_value=[0.2]))
    create = AsyncMock()
    monkeypatch.setattr(items.ItemRepository, "create", create)
    asyncio.run(items.create_item(article(content="Body text."), SimpleNamespace(id=uuid.uuid4()), None))
    assert [c.content for c in create.await_args.kwargs["chunks"]] == ["Body text."]


def test_stored_content_is_capped():
    assert len(article(content="x" * (MAX_CONTENT_CHARS + 5)).content) == MAX_CONTENT_CHARS


def test_article_body_keeps_headings_and_drops_navigation():
    paragraph = "Chunking splits a long document into passages that can be retrieved on their own. " * 4
    html = (
        "<html><body><nav><a href='/'>Home</a><a href='/login'>Sign in</a></nav>"
        f"<article><h1>Chunking</h1><p>{paragraph}</p><h2>Overlap</h2><p>{paragraph}</p></article>"
        "</body></html>"
    )
    body = extract_article_body(html, "https://example.com/post")
    assert "## Overlap" in body
    assert "Sign in" not in body


@pytest.mark.parametrize("overrides", [{"chunk_size": 50}, {"chunk_size": 9000}, {"chunk_overlap": 600}])
def test_invalid_chunk_settings_fail_at_startup(overrides):
    with pytest.raises(ValidationError):
        Settings(**overrides)
