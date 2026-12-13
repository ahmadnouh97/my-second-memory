"""Compare chunk sizes through the real hybrid search, on a throwaway database.

Run from backend/ against an empty PostgreSQL+pgvector database whose name
contains "eval", after `alembic upgrade head` with the same DATABASE_URL:

    python scripts/compare_chunking.py --output ../examples/results/chunking.json

Calls the real embedding API with GOOGLE_API_KEY. Vectors are cached on disk,
so an interrupted or repeated run does not pay for the same text twice.
The documents are README files of installed dependencies (see the dataset).
"""
import argparse
import asyncio
import hashlib
import importlib.metadata
import json
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import delete, select  # noqa: E402

from app.config import settings  # noqa: E402
from app.database import AsyncSessionLocal, engine  # noqa: E402
from app.errors import RateLimitError  # noqa: E402
from app.models.item import Item  # noqa: E402
from app.models.item_chunk import ItemChunk  # noqa: E402
from app.models.user import User  # noqa: E402
from app.repositories.item_repository import ItemRepository  # noqa: E402
from app.schemas.item import ItemCreate  # noqa: E402
from app.services import embedding_service as embeddings  # noqa: E402
from app.services.indexing_service import build_chunks  # noqa: E402
from app.services.search_service import hybrid_search  # noqa: E402
from scripts.evaluate_search import score  # noqa: E402

KS = (1, 3, 5)
# (name, store article text?, chunk size, overlap). Size None means no chunks;
# WHOLE means a single vector for the article, the control for chunking itself.
WHOLE = 0
CONFIGS = [
    ("title+summary only (before)", False, None, None),
    ("full text, no chunks", True, None, None),
    ("one vector per article", True, WHOLE, 0),
    ("chunks 500/75", True, 500, 75),
    ("chunks 1000/150", True, 1000, 150),
    ("chunks 2000/300", True, 2000, 300),
    ("chunks 1000/0", True, 1000, 0),
]


class CachedEmbeddings:
    """Wrap the app's embedding calls with a disk cache and patience on 429s."""

    def __init__(self, path: Path):
        self.path = path
        self.cache = json.loads(path.read_text()) if path.exists() else {}
        self.new_texts = 0
        service = embeddings.embedding_service
        self.documents, self.query = service.encode_documents, service.encode

        async def encode_documents(texts):
            return await self.get("document", texts)

        async def encode(text):
            return (await self.get("query", [text]))[0]

        async def encode_for_item(title, summary):
            return (await self.get("document", [title if not summary else f"{title}. {summary}"]))[0]

        service.encode_documents, service.encode, service.encode_for_item = encode_documents, encode, encode_for_item

    def key(self, task, text):
        return hashlib.sha256(f"{embeddings.EMBEDDING_MODEL}|{task}|{text}".encode()).hexdigest()

    async def get(self, task, texts):
        missing = [t for t in dict.fromkeys(texts) if self.key(task, t) not in self.cache]
        for start in range(0, len(missing), 20):
            batch = missing[start:start + 20]
            for attempt in range(10):
                try:
                    vectors = await self.documents(batch) if task == "document" else [await self.query(t) for t in batch]
                    break
                except RateLimitError:
                    if attempt == 9:
                        raise
                    print("  rate limited; waiting 65 s", file=sys.stderr, flush=True)
                    await asyncio.sleep(65)
            self.cache.update({self.key(task, t): v for t, v in zip(batch, vectors, strict=True)})
            self.new_texts += len(batch)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.cache))
        return [self.cache[self.key(task, t)] for t in texts]


def load_documents(dataset):
    documents = {}
    for name in dataset["documents"]:
        meta = importlib.metadata.metadata(name)
        body = (meta.get_payload() or meta.get("Description") or "").replace("\r\n", "\n")
        documents[name] = {
            "url": f"https://pypi.org/project/{name}/",
            "version": importlib.metadata.version(name),
            "summary": meta.get("Summary"),
            "content": body[:dataset["max_chars_per_document"]],
        }
    for case in dataset["queries"]:
        if squash(case["evidence"]) not in squash(documents[case["relevant"]]["content"]):
            raise SystemExit(f"Label {case['id']}: evidence not found in {case['relevant']}")
    return documents


def squash(text):
    return " ".join(text.split())


async def run_config(db, user_id, documents, queries, store_content, size, overlap):
    repo = ItemRepository(db)
    await db.execute(delete(Item).where(Item.user_id == user_id))
    await db.commit()
    chunk_count = 0
    for name, doc in documents.items():
        data = ItemCreate(
            url=doc["url"], title=name, summary=doc["summary"], content_type="other",
            content=doc["content"] if store_content else None,
        )
        embedding = await embeddings.embedding_service.encode_for_item(data.title, data.summary)
        chunks = []
        if size == WHOLE:
            # The model reads about 2,048 tokens and silently drops the rest.
            text = f"{name}\n\n{data.content}"
            vector = (await embeddings.embedding_service.encode_documents([text]))[0]
            chunks = [ItemChunk(chunk_index=0, content=data.content, embedding=vector)]
            chunk_count += 1
        elif size:
            settings.chunk_size, settings.chunk_overlap = size, overlap
            chunks = await build_chunks(data.title, data.content)
            if chunks is None:
                raise SystemExit("Embedding failed; rerun to resume from the cache")
            chunk_count += len(chunks)
        await repo.create(data, embedding=embedding, user_id=user_id, chunks=chunks)

    rows = []
    for case in queries:
        results = await hybrid_search(repo, case["query"], user_id=user_id, limit=max(KS))
        ranked = [item.url for item in results]
        relevant = [documents[case["relevant"]]["url"]]
        row = {"id": case["id"], "top": [item.title for item in results][:5]}
        for k in KS:
            row[f"recall@{k}"] = score(ranked, relevant, k)["recall"]
        row["reciprocal_rank@5"] = score(ranked, relevant, 5)["reciprocal_rank"]
        if size:  # not meaningful when one "passage" is the whole article
            row["passage_hit@5"] = await passage_hit(db, user_id, documents, case)
        rows.append(row)

    mean = lambda key: round(statistics.mean(r[key] for r in rows), 3)  # noqa: E731
    summary = {f"recall@{k}": mean(f"recall@{k}") for k in KS}
    summary["mrr@5"] = mean("reciprocal_rank@5")
    if size:
        summary["passage_hit@5"] = mean("passage_hit@5")
    return {"chunks": chunk_count, **summary, "queries": rows}


async def passage_hit(db, user_id, documents, case):
    """Is the answering text among the 5 nearest chunks of the whole library?"""
    vector = await embeddings.embedding_service.encode(case["query"])
    result = await db.execute(
        select(Item.title, ItemChunk.content)
        .join(ItemChunk, ItemChunk.item_id == Item.id)
        .where(Item.user_id == user_id)
        .order_by(ItemChunk.embedding.cosine_distance(vector))
        .limit(5)
    )
    evidence = squash(case["evidence"])
    return float(any(title == case["relevant"] and evidence in squash(text) for title, text in result.all()))


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=ROOT / "examples/chunking-eval.json")
    parser.add_argument("--cache", type=Path, default=ROOT / "temp/embedding-cache.json")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--configs", nargs="+", choices=[c[0] for c in CONFIGS],
                        help="run only these; the output file then holds only these")
    args = parser.parse_args()
    if "eval" not in (engine.url.database or ""):
        raise SystemExit("Refusing to run: DATABASE_URL must name a throwaway database containing 'eval'")

    dataset = json.loads(args.dataset.read_text(encoding="utf-8"))
    documents = load_documents(dataset)
    cache = CachedEmbeddings(args.cache)
    report = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "embedding_model": embeddings.EMBEDDING_MODEL,
        "documents": {n: {"version": d["version"], "chars": len(d["content"])} for n, d in documents.items()},
        "query_count": len(dataset["queries"]),
        "configs": {},
    }
    async with AsyncSessionLocal() as db:
        email = "chunking-eval@example.com"
        user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
        if not user:
            user = User(email=email, password_hash="LOGIN_DISABLED")
            db.add(user)
            await db.commit()
        for name, store_content, size, overlap in CONFIGS:
            if args.configs and name not in args.configs:
                continue
            result = await run_config(db, user.id, documents, dataset["queries"], store_content, size, overlap)
            report["configs"][name] = result
            print(f"{name:30}", {k: v for k, v in result.items() if k != "queries"}, flush=True)
            if args.output:  # written after each config so a quota stop keeps results
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    await engine.dispose()
    print(f"Newly embedded texts this run: {cache.new_texts}", file=sys.stderr)


if __name__ == "__main__":
    asyncio.run(main())
