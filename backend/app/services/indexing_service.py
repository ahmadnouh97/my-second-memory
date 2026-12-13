"""Turn an item's article text into embedded chunks."""
import logging

import httpx
from google.api_core.exceptions import GoogleAPICallError
from google.genai.errors import APIError

from app.config import settings
from app.errors import RateLimitError
from app.models.item_chunk import ItemChunk
from app.services.chunking import Chunk, chunk_text
from app.services.embedding_service import embedding_service

MAX_CHUNKS_PER_ITEM = 200
logger = logging.getLogger(__name__)


def embedding_input(title: str, chunk: Chunk) -> str:
    """A passage alone often loses its subject, so embed it with title and section."""
    header = title if not chunk.heading else f"{title} > {chunk.heading}"
    return f"{header}\n\n{chunk.text}"


async def build_chunks(title: str, content: str | None) -> list[ItemChunk] | None:
    """Chunk and embed article text.

    Returns [] when there is no text, and None when the embedding provider fails:
    the item is still saved and stays findable by title, summary and full text.
    `scripts/backfill_chunks.py` fills in missing chunks later.
    """
    chunks = chunk_text(content or "", settings.chunk_size, settings.chunk_overlap)
    chunks = chunks[:MAX_CHUNKS_PER_ITEM]
    if not chunks:
        return []
    try:
        embeddings = await embedding_service.encode_documents(
            [embedding_input(title, chunk) for chunk in chunks]
        )
    except (RateLimitError, APIError, GoogleAPICallError, httpx.HTTPError, TimeoutError) as exc:
        logger.warning("Item saved without chunks: %s", type(exc).__name__)
        return None
    return [
        ItemChunk(chunk_index=c.index, heading=c.heading, content=c.text, embedding=e)
        for c, e in zip(chunks, embeddings, strict=True)
    ]
