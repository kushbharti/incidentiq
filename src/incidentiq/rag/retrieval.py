"""Hybrid retrieval combining PostgreSQL pgvector search and BM25 with RRF fusion."""

from __future__ import annotations

import hashlib
import math
import threading
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field
from rank_bm25 import BM25Okapi
from sqlalchemy import delete, select

from incidentiq.db.models import EMBEDDING_DIM, KnowledgeChunkORM
from incidentiq.db.session import DatabaseManager
from incidentiq.rag.ingestion import (
    DocumentChunk,
    RetrievedChunk,
    load_and_chunk_documents,
    tokenize_for_bm25,
)

RRF_K = 60


class IngestionSummary(BaseModel):
    """Statistics returned after syncing the knowledge base index."""

    model_config = ConfigDict(extra="forbid")

    docs_dir: str
    total_chunks: int = Field(ge=0)
    added_or_updated: int = Field(ge=0)
    skipped_unchanged: int = Field(ge=0)
    removed_stale: int = Field(ge=0)
    backend: str


class KnowledgeDocumentSummary(BaseModel):
    """Metadata summary for a single indexed knowledge-base document."""

    model_config = ConfigDict(extra="forbid")

    source_path: str
    title: str
    service: str
    doc_type: str
    date: str | None = None
    chunk_count: int = Field(ge=1)


def compute_local_embedding(text: str, *, dim: int = EMBEDDING_DIM) -> list[float]:
    """Deterministic local feature-hashing embedding (zero external model downloads)."""
    vec = [0.0] * dim
    tokens = tokenize_for_bm25(text)
    if not tokens:
        return vec
    for tok in tokens:
        digest = hashlib.blake2b(tok.encode("utf-8"), digest_size=8).digest()
        idx = int.from_bytes(digest[:4], "little") % dim
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[idx] += sign
    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0:
        vec = [v / norm for v in vec]
    return vec


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=False))


class HybridKnowledgeBase:
    """Hybrid vector (PostgreSQL pgvector) + keyword (BM25) retriever with source attribution."""

    def __init__(
        self,
        *,
        docs_dir: Path,
        db: DatabaseManager | None = None,
    ) -> None:
        self._docs_dir = docs_dir
        self._db = db
        self._lock = threading.Lock()
        self._chunks: dict[str, DocumentChunk] = {}
        self._vectors: dict[str, list[float]] = {}
        self._bm25_order: list[str] = []
        self._bm25: BM25Okapi | None = None
        self._backend = "pgvector+bm25" if db is not None else "memory-vector+bm25"

    @property
    def docs_dir(self) -> Path:
        return self._docs_dir

    @property
    def chunk_count(self) -> int:
        with self._lock:
            return len(self._chunks)

    def hydrate_from_db(self) -> int:
        """Load existing chunks from PostgreSQL into the in-memory BM25 index on startup."""
        if self._db is None:
            return 0
        with self._db.session() as session:
            rows = session.scalars(select(KnowledgeChunkORM)).all()
            loaded: dict[str, DocumentChunk] = {}
            for row in rows:
                loaded[row.chunk_id] = DocumentChunk(
                    chunk_id=row.chunk_id,
                    doc_id=row.doc_id,
                    source_path=row.source_path,
                    title=row.title,
                    section=row.section,
                    service=row.service,
                    doc_type=row.doc_type,
                    date=row.date,
                    content=row.content,
                    content_hash=row.content_hash,
                )
        with self._lock:
            self._chunks = loaded
            self._rebuild_bm25()
            return len(loaded)

    def list_documents(self) -> list[KnowledgeDocumentSummary]:
        """Return aggregated metadata for all currently indexed source documents."""
        with self._lock:
            grouped: dict[str, KnowledgeDocumentSummary] = {}
            for chunk in self._chunks.values():
                existing = grouped.get(chunk.source_path)
                if existing is None:
                    grouped[chunk.source_path] = KnowledgeDocumentSummary(
                        source_path=chunk.source_path,
                        title=chunk.title,
                        service=chunk.service,
                        doc_type=chunk.doc_type,
                        date=chunk.date,
                        chunk_count=1,
                    )
                else:
                    grouped[chunk.source_path] = existing.model_copy(
                        update={"chunk_count": existing.chunk_count + 1}
                    )
            return sorted(grouped.values(), key=lambda d: d.source_path)

    def ingest(self) -> IngestionSummary:
        """Incrementally index documents into PostgreSQL pgvector (or memory) and BM25."""
        loaded = load_and_chunk_documents(self._docs_dir)
        new_map = {chunk.chunk_id: chunk for chunk in loaded}

        with self._lock:
            if self._db is not None:
                with self._db.session() as session:
                    existing_rows = session.scalars(select(KnowledgeChunkORM)).all()
                    existing_hashes = {r.chunk_id: r.content_hash for r in existing_rows}
                    stale_ids = [cid for cid in existing_hashes if cid not in new_map]
                    changed = [
                        chunk
                        for chunk in loaded
                        if existing_hashes.get(chunk.chunk_id) != chunk.content_hash
                    ]
                    if stale_ids:
                        session.execute(
                            delete(KnowledgeChunkORM).where(
                                KnowledgeChunkORM.chunk_id.in_(stale_ids)
                            )
                        )
                    for chunk in changed:
                        doc_text = f"{chunk.title}\n{chunk.section}\n{chunk.content}"
                        emb = compute_local_embedding(doc_text)
                        existing = session.get(KnowledgeChunkORM, chunk.chunk_id)
                        if existing is None:
                            session.add(
                                KnowledgeChunkORM(
                                    chunk_id=chunk.chunk_id,
                                    doc_id=chunk.doc_id,
                                    source_path=chunk.source_path,
                                    title=chunk.title,
                                    section=chunk.section,
                                    service=chunk.service,
                                    doc_type=chunk.doc_type,
                                    date=chunk.date,
                                    content=chunk.content,
                                    content_hash=chunk.content_hash,
                                    embedding=emb,
                                )
                            )
                        else:
                            existing.doc_id = chunk.doc_id
                            existing.source_path = chunk.source_path
                            existing.title = chunk.title
                            existing.section = chunk.section
                            existing.service = chunk.service
                            existing.doc_type = chunk.doc_type
                            existing.date = chunk.date
                            existing.content = chunk.content
                            existing.content_hash = chunk.content_hash
                            existing.embedding = emb
                skipped = len(loaded) - len(changed)
            else:
                existing_hashes = {cid: c.content_hash for cid, c in self._chunks.items()}
                stale_ids = [cid for cid in existing_hashes if cid not in new_map]
                changed = [
                    chunk
                    for chunk in loaded
                    if existing_hashes.get(chunk.chunk_id) != chunk.content_hash
                ]
                for cid in stale_ids:
                    self._vectors.pop(cid, None)
                for chunk in changed:
                    doc_text = f"{chunk.title}\n{chunk.section}\n{chunk.content}"
                    self._vectors[chunk.chunk_id] = compute_local_embedding(doc_text)
                skipped = len(loaded) - len(changed)

            self._chunks = new_map
            self._rebuild_bm25()

            return IngestionSummary(
                docs_dir=str(self._docs_dir),
                total_chunks=len(self._chunks),
                added_or_updated=len(changed),
                skipped_unchanged=skipped,
                removed_stale=len(stale_ids),
                backend=self._backend,
            )

    def _rebuild_bm25(self) -> None:
        if not self._chunks:
            self._bm25_order = []
            self._bm25 = None
            return
        self._bm25_order = sorted(self._chunks.keys())
        corpus_tokens = [
            tokenize_for_bm25(
                f"{self._chunks[cid].title} {self._chunks[cid].section} "
                f"{self._chunks[cid].service} {self._chunks[cid].content}"
            )
            for cid in self._bm25_order
        ]
        self._bm25 = BM25Okapi(corpus_tokens)

    def search(
        self,
        query: str,
        *,
        top_k: int = 4,
        service: str | None = None,
    ) -> list[RetrievedChunk]:
        """Retrieve top_k chunks combining pgvector cosine similarity and BM25 via RRF."""
        cleaned = query.strip()
        if not cleaned or top_k <= 0:
            return []

        with self._lock:
            if not self._chunks:
                return []

            candidate_k = min(max(top_k * 3, 6), len(self._chunks))
            vector_ranks: dict[str, int] = {}
            bm25_ranks: dict[str, int] = {}

            # --- Vector ranking (pgvector in PostgreSQL or in-memory fallback for unit tests) ---
            q_emb = compute_local_embedding(cleaned)
            if self._db is not None:
                with self._db.session() as session:
                    rows = session.scalars(
                        select(KnowledgeChunkORM)
                        .order_by(KnowledgeChunkORM.embedding.cosine_distance(q_emb))
                        .limit(candidate_k)
                    ).all()
                    for rank, row in enumerate(rows, start=1):
                        if row.chunk_id in self._chunks:
                            vector_ranks[row.chunk_id] = rank
            else:
                scored_vecs = sorted(
                    (
                        (cid, _cosine_similarity(q_emb, vec))
                        for cid, vec in self._vectors.items()
                        if cid in self._chunks
                    ),
                    key=lambda pair: pair[1],
                    reverse=True,
                )
                for rank, (cid, _) in enumerate(scored_vecs[:candidate_k], start=1):
                    vector_ranks[cid] = rank

            # --- Keyword ranking (BM25) ---
            if self._bm25 is not None and self._bm25_order:
                q_tokens = tokenize_for_bm25(cleaned)
                if q_tokens:
                    scores = self._bm25.get_scores(q_tokens)
                    ranked_pairs = sorted(
                        (
                            (self._bm25_order[idx], float(score))
                            for idx, score in enumerate(scores)
                            if score > 0.0
                        ),
                        key=lambda pair: pair[1],
                        reverse=True,
                    )
                    # BM25Okapi yields IDF <= 0 when a term appears in every doc (e.g., 1-doc KB).
                    if not ranked_pairs:
                        q_set = set(q_tokens)
                        overlap_pairs: list[tuple[str, float]] = []
                        for cid in self._bm25_order:
                            c = self._chunks[cid]
                            doc_toks = set(
                                tokenize_for_bm25(f"{c.title} {c.section} {c.service} {c.content}")
                            )
                            overlap = len(q_set & doc_toks)
                            if overlap > 0:
                                overlap_pairs.append((cid, float(overlap)))
                        ranked_pairs = sorted(overlap_pairs, key=lambda pair: pair[1], reverse=True)
                    for rank, (cid, _) in enumerate(ranked_pairs[:candidate_k], start=1):
                        bm25_ranks[cid] = rank

            all_ids = set(vector_ranks) | set(bm25_ranks)
            if not all_ids:
                return []

            fused: list[RetrievedChunk] = []
            svc_filter = service.strip().lower() if service else None
            for cid in all_ids:
                chunk = self._chunks[cid]
                score = 0.0
                if cid in vector_ranks:
                    score += 1.0 / (RRF_K + vector_ranks[cid])
                if cid in bm25_ranks:
                    score += 1.0 / (RRF_K + bm25_ranks[cid])
                if svc_filter and chunk.service == svc_filter:
                    score += 0.002

                fused.append(
                    RetrievedChunk(
                        chunk_id=chunk.chunk_id,
                        source_path=chunk.source_path,
                        title=chunk.title,
                        section=chunk.section,
                        service=chunk.service,
                        doc_type=chunk.doc_type,
                        date=chunk.date,
                        content=chunk.content,
                        score=round(score, 6),
                        vector_rank=vector_ranks.get(cid),
                        bm25_rank=bm25_ranks.get(cid),
                    )
                )

            fused.sort(key=lambda item: item.score, reverse=True)
            return fused[:top_k]
