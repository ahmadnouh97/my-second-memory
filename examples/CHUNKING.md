# Article chunking

## What happens

1. **Extract.** For general web pages (content type `other`), `trafilatura` returns the main text as markdown, without menus and footers. The preview sends it to the client, which sends it back on save.
2. **Split.** `app/services/chunking.py` cuts at headings first, then packs whole paragraphs up to `CHUNK_SIZE` characters. A paragraph that is too long is cut at a sentence end, else at a space.
3. **Embed.** Each chunk is embedded as `title > section` plus the chunk text, with `gemini-embedding-001` (768 dimensions, `RETRIEVAL_DOCUMENT`), up to 100 chunks per request.
4. **Store.** `item_chunks` rows belong to an item and are deleted with it.
5. **Search.** An item's vector score is its best cosine similarity across the title/summary embedding and all its chunks. That single ranking is fused with the full-text ranking by RRF, as before. Results are still saved items.

## Why these choices

| Choice | Reason | Cost or limit |
|---|---|---|
| Split on headings and paragraphs | A passage about one thing gives a sharper vector than a cut in mid-sentence | Depends on the extractor keeping structure |
| Merge sections under a quarter of the size | Avoids many tiny chunks in documents with many headings | A merged chunk is labelled with its first section only |
| Size in characters | No tokenizer dependency | Token counts differ by language; Arabic and code use more tokens per character |
| Overlap inside a section only | An idea that straddles a cut survives in one piece | More chunks to embed and store |
| Title and section added to each embedding | "It defaults to 15 seconds" says nothing without its subject | Chunks must be re-embedded when an item is renamed |
| Best chunk per item (max), one vector ranking | A long article gets one vote, the same as a short bookmark | An article with many relevant passages scores no higher than one with a single good passage |
| Full text stays on the item | `items.fts_vector` already covers title, summary and the whole body | `ts_rank` is not length-normalized, so long articles may rank higher on keywords |
| No approximate vector index on chunks | Exact search is accurate with owner and tag filters, and fast for one person's library | Needs HNSW or similar if chunks reach the hundreds of thousands |
| Save the item even if chunk embedding fails | A rate limit should not lose a saved link | Run `scripts/backfill_chunks.py` afterwards |

Not covered: the chat assistant still reads titles and summaries only, so chunking helps it find an article but not quote from it. PDFs, videos and pages that need JavaScript are not extracted.

## Setup

```bash
docker compose up -d --build
docker compose exec backend uv run alembic upgrade head
docker compose exec backend uv run python scripts/backfill_chunks.py --fetch   # existing items
```

`CHUNK_SIZE` (default 1000) and `CHUNK_OVERLAP` (default 150) are environment variables. After changing them, run `backfill_chunks.py --rebuild`.

## Comparing chunk sizes

`chunking-eval.json` holds 32 hand-written queries over the README files of 16 installed dependencies (first 12,000 characters of each). Each query has one relevant document and a verbatim string from the answering passage. `backend/scripts/compare_chunking.py` indexes the documents under each setting and runs the application's own hybrid search.

It reports item Recall@1/3/5 and MRR@5 (what a user sees), plus `passage_hit@5`: whether the answering text is among the five nearest chunks. The last one favours larger chunks, which carry more text each, so read it together with the item metrics.

From `backend/`, against an empty database whose name contains `eval`:

```bash
export DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/chunking_eval
uv run alembic upgrade head
uv run python scripts/compare_chunking.py --output ../examples/results/chunking.json
```

## Results

Not measured yet. The comparison needs a PostgreSQL database with pgvector.
