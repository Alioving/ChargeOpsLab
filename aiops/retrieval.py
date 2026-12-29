"""Hybrid retrieval: permission filter -> BM25 + vectors -> reciprocal rank fusion."""
import hashlib
import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import httpx

from .security import Principal

KNOWLEDGE = Path(__file__).resolve().parent.parent / "knowledge"
# Measured cut-offs. With bge-m3 the right runbook scored 0.50 or more and off-topic questions 0.43 or
# less (docs/RESULTS.md). nomic-embed-text overlaps, so it has no usable cut-off.
TOPIC_CUTOFF = {"bge-m3": 0.46}
Embedder = Callable[[list[str]], list[list[float]]]


@dataclass(frozen=True)
class Chunk:
    id: str
    doc: str
    operator: str
    scope: str
    status: str
    text: str


def load(folder: Path = KNOWLEDGE) -> list[Chunk]:
    """One chunk per '##' section, each carrying its document's title and permissions."""
    chunks = []
    for path in sorted(folder.glob("*.md")):
        _, header, body = path.read_text(encoding="utf-8").split("---\n", 2)
        meta = dict(line.split(": ", 1) for line in header.strip().splitlines())
        sections = [s.strip() for s in re.split(r"^## ", body, flags=re.M) if s.strip()]
        for number, section in enumerate(sections, 1):
            chunks.append(Chunk(f"kb:{meta['id']}#{number}", meta["id"], meta["operator"],
                                meta["scope"], meta["status"], f"{meta['title']}\n{section}"))
    return chunks


def tokens(text: str) -> list[str]:
    """English words and codes, plus overlapping pairs of Chinese characters."""
    text = text.lower()
    found = re.findall(r"[a-z0-9_:]+", text)
    for run in re.findall(r"[\u4e00-\u9fff]+", text):
        found += [run[i:i + 2] for i in range(max(1, len(run) - 1))]
    return found


def hashing_embedder(texts: list[str], size: int = 512) -> list[list[float]]:
    """Offline stand-in based on spelling. It does NOT understand meaning."""
    out = []
    for text in texts:
        vector = [0.0] * size
        for word in tokens(text):
            padded = f"<{word}>"
            for i in range(max(1, len(padded) - 2)):
                digest = hashlib.md5(padded[i:i + 3].encode()).digest()
                vector[int.from_bytes(digest[:4], "big") % size] += 1 if digest[4] % 2 else -1
        out.append(vector)
    return out


def ollama_embedder(url: str, model: str) -> Embedder:
    def embed(texts: list[str]) -> list[list[float]]:
        reply = httpx.post(f"{url}/api/embed", json={"model": model, "input": texts},
                           timeout=60, trust_env=False)
        reply.raise_for_status()
        return reply.json()["embeddings"]
    return embed


def cosine(a: list[float], b: list[float]) -> float:
    size = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b)) / size if size else 0.0


class Retriever:
    def __init__(self, chunks: list[Chunk] | None = None, embed: Embedder = hashing_embedder,
                 min_cosine: float = 0.2, topic_filter: bool = False):
        self.chunks = load() if chunks is None else chunks
        self.embed, self.min_cosine, self.topic_filter = embed, min_cosine, topic_filter
        self.words = {c.id: Counter(tokens(c.text)) for c in self.chunks}
        self._vectors: dict[str, list[float]] | None = None
        content = "".join(c.id + c.status + c.text for c in self.chunks)
        self.version = hashlib.sha256(content.encode()).hexdigest()[:12]

    def visible(self, who: Principal) -> list[Chunk]:
        """Applied BEFORE ranking, so hidden text cannot affect scores or leak."""
        return [c for c in self.chunks if c.status == "current"
                and (c.operator == "shared" or c.operator in who.operators)
                and (c.scope == "all" or c.scope == who.role or who.role == "lead")]

    def lexical(self, query: str, pool: list[Chunk]) -> list[str]:
        """BM25 with the usual k1=1.5, b=0.75."""
        if not pool:
            return []
        average = sum(self.words[c.id].total() for c in pool) / len(pool)
        scores = {}
        for chunk in pool:
            counts, score = self.words[chunk.id], 0.0
            for word in set(tokens(query)):
                if counts[word]:
                    df = sum(1 for c in pool if self.words[c.id][word])
                    idf = math.log(1 + (len(pool) - df + 0.5) / (df + 0.5))
                    norm = 1.5 * (0.25 + 0.75 * counts.total() / average)
                    score += idf * counts[word] * 2.5 / (counts[word] + norm)
            if score:
                scores[chunk.id] = score
        return sorted(scores, key=lambda k: (-scores[k], k))

    def dense(self, query: str, pool: list[Chunk], who: Principal) -> list[str]:
        if self._vectors is None:
            vectors = self.embed([c.text for c in self.chunks])
            self._vectors = {c.id: v for c, v in zip(self.chunks, vectors, strict=True)}
        target = self.embed([query])[0]
        scores = {c.id: cosine(target, self._vectors[c.id]) for c in pool}
        return sorted((k for k in scores if scores[k] >= self.min_cosine),
                      key=lambda k: (-scores[k], k))

    def search(self, query: str, who: Principal, k: int = 3, mode: str = "hybrid") -> list[Chunk]:
        pool = self.visible(who)
        rankings = []
        if mode in ("hybrid", "lexical"):
            rankings.append(self.lexical(query, pool))
        if mode in ("hybrid", "dense"):
            rankings.append(self.dense(query, pool, who))
            if self.topic_filter and not rankings[-1]:
                return []  # nothing has a similar meaning, so shared words are a coincidence
        fused: Counter[str] = Counter()
        for ranking in rankings:
            for position, key in enumerate(ranking, 1):
                fused[key] += 1 / (60 + position)
        by_id = {c.id: c for c in pool}
        return [by_id[key] for key in sorted(fused, key=lambda x: (-fused[x], x))[:k]]


class PgRetriever(Retriever):
    """Vectors live in PostgreSQL (pgvector). The same permission filter runs inside the SQL."""

    def __init__(self, db: Any, model: str, **options: Any):
        super().__init__(**options)
        self.db, self.key = db, f"{self.version}:{model}"
        with db.connection() as c:
            c.execute("SELECT pg_advisory_xact_lock(710003)")  # only one server builds the index
            c.execute("CREATE EXTENSION IF NOT EXISTS vector")
            c.execute("CREATE TABLE IF NOT EXISTS kb_vectors(build TEXT, id TEXT, operator TEXT, "
                      "scope TEXT, status TEXT, embedding vector, PRIMARY KEY(build, id))")
            if c.execute("SELECT 1 FROM kb_vectors WHERE build=%s LIMIT 1", (self.key,)).fetchone():
                return
            vectors = self.embed([x.text for x in self.chunks])
            for x, v in zip(self.chunks, vectors, strict=True):
                c.execute("INSERT INTO kb_vectors VALUES (%s,%s,%s,%s,%s,%s::vector)",
                          (self.key, x.id, x.operator, x.scope, x.status, str(v)))

    def dense(self, query: str, pool: list[Chunk], who: Principal) -> list[str]:
        target = str(self.embed([query])[0])
        with self.db.connection() as c:
            found = c.execute(
                "SELECT id FROM (SELECT id, 1 - (embedding <=> %s::vector) AS score FROM kb_vectors "
                "WHERE build=%s AND status='current' AND operator = ANY(%s) "
                "AND (%s OR scope = ANY(%s))) AS ranked WHERE score >= %s ORDER BY score DESC, id",
                (target, self.key, ["shared", *who.operators], who.role == "lead",
                 ["all", who.role], self.min_cosine)).fetchall()
        return [row["id"] for row in found]
