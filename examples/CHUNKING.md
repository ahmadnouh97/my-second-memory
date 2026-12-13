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

Measured on December 13, 2026 ([full output](results/chunking.json)): PostgreSQL 16 with pgvector, real `gemini-embedding-001` requests, 32 queries over 16 documents (about 182,000 characters).

| Setting | Chunks | Recall@1 | Recall@3 | Recall@5 | MRR@5 | passage_hit@5 |
|---|---:|---:|---:|---:|---:|---:|
| Title and summary only (before) | 0 | 0.750 | 0.844 | 0.969 | 0.823 | n/a |
| Full text saved, no chunks | 0 | 0.781 | 0.875 | 0.969 | 0.846 | n/a |
| Chunks 500, overlap 75 | 567 | 1.000 | 1.000 | 1.000 | 1.000 | 0.969 |
| Chunks 1000, overlap 150 | 306 | 1.000 | 1.000 | 1.000 | 1.000 | 0.938 |
| Chunks 2000, overlap 300 | 182 | 0.969 | 1.000 | 1.000 | 0.979 | 0.938 |

### What this shows, and what it does not

- Making the article body searchable by meaning helped on this set: the right document ranked first for 32 of 32 queries at 500 and 1000 characters, against 25 of 32 for hybrid search with embeddings on title and summary only and keywords over the body.
- It does **not** pick a chunk size. The three sizes differ by one query at most, and the item metrics are at their ceiling.
- It does **not** show that chunking beats a single embedding per article. That control and the no-overlap setting are in the script but not measured: the free embedding quota (1,000 requests per day) ran out.
- The set is small and easy to overfit: the labels and queries were written by an AI assistant while reading the documents, and READMEs have unusually clean headings. Treat the numbers as a check of the pipeline, not as accuracy on real saved articles.

The default stays at 1000/150: it matched 500 on the item metrics with about half as many embeddings, which matters under a daily quota.

To run the two missing settings (cached vectors are reused):

```bash
uv run python scripts/compare_chunking.py --output ../examples/results/chunking.json
```

## Quota

Each chunk counts as one embedding request. A 10,000-character article costs about 15 at the default size, and the largest stored article about 115 or more (the hard cap is 200 chunks). Saving long articles can use up a free-tier day quickly.

## Exact vector search on items

The older `items.embedding` index was IVFFlat with 100 lists, created on an empty table. When PostgreSQL used it with the default single probe, search could miss rows: forcing the index on 16 items returned 13. Migration 007 drops it, so vector search on items is exact, as it is on chunks. PostgreSQL chose an exact scan by itself on the small test table, so the figures above are unaffected.
