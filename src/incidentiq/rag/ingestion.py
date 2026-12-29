"""Document loading, frontmatter parsing, normalization, and bounded chunking."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

from incidentiq.core.security import redact_secrets

SUPPORTED_EXTENSIONS = frozenset({".md", ".txt"})
DEFAULT_CHUNK_SIZE_CHARS = 900
DEFAULT_CHUNK_OVERLAP_CHARS = 120
_FRONTMATTER_RE = re.compile(r"^---\s*\n(?P<meta>.*?)\n---\s*\n(?P<body>.*)$", re.DOTALL)
_HEADING_RE = re.compile(r"^(#{1,3})\s+(?P<title>.+?)\s*$")
_TOKEN_RE = re.compile(r"[A-Za-z0-9_./-]+")


class DocumentChunk(BaseModel):
    """Normalized knowledge-base chunk preserving exact source attribution."""

    model_config = ConfigDict(extra="forbid")

    chunk_id: str
    doc_id: str
    source_path: str
    title: str
    section: str
    service: str = "general"
    doc_type: str = "doc"
    date: str | None = None
    content: str = Field(min_length=1)
    content_hash: str


class RetrievedChunk(BaseModel):
    """Chunk returned by hybrid retrieval with RRF and component scores."""

    model_config = ConfigDict(extra="forbid")

    chunk_id: str
    source_path: str
    title: str
    section: str
    service: str
    doc_type: str
    date: str | None = None
    content: str
    score: float
    vector_rank: int | None = None
    bm25_rank: int | None = None


def tokenize_for_bm25(text: str) -> list[str]:
    """Simple identifier-preserving tokenizer for BM25 keyword search."""
    tokens: list[str] = []
    for raw in _TOKEN_RE.findall(text.lower()):
        cleaned = raw.strip("._-/")
        if not cleaned:
            continue
        tokens.append(cleaned)
        # Also split dotted/slashed/underscored symbols for partial identifier matching.
        for part in re.split(r"[._/\-]+", cleaned):
            if part and part != cleaned and len(part) >= 2:
                tokens.append(part)
    return tokens


def _parse_frontmatter(raw_text: str, *, fallback_title: str) -> tuple[dict[str, str], str]:
    normalized = raw_text.replace("\r\n", "\n").replace("\r", "\n").strip()
    match = _FRONTMATTER_RE.match(normalized)
    if not match:
        return {"title": fallback_title, "service": "general", "doc_type": "doc"}, normalized

    meta_raw: Any
    try:
        meta_raw = yaml.safe_load(match.group("meta"))
    except yaml.YAMLError:
        meta_raw = {}
    meta_dict = meta_raw if isinstance(meta_raw, dict) else {}

    metadata = {
        "title": str(meta_dict.get("title") or fallback_title).strip(),
        "service": str(meta_dict.get("service") or "general").strip().lower(),
        "doc_type": str(meta_dict.get("doc_type") or "doc").strip().lower(),
    }
    if meta_dict.get("date") is not None:
        metadata["date"] = str(meta_dict["date"]).strip()
    return metadata, match.group("body").strip()


def _split_by_headings(body: str, *, default_section: str) -> list[tuple[str, str]]:
    sections: list[tuple[str, str]] = []
    current_heading = default_section
    buffer: list[str] = []

    for line in body.splitlines():
        heading_match = _HEADING_RE.match(line.strip())
        if heading_match:
            content = "\n".join(buffer).strip()
            if content:
                sections.append((current_heading, content))
            current_heading = heading_match.group("title").strip()
            buffer = []
        else:
            buffer.append(line)

    trailing = "\n".join(buffer).strip()
    if trailing:
        sections.append((current_heading, trailing))
    return sections


def _chunk_text(text: str, *, chunk_size: int, overlap: int) -> list[str]:
    compact = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(compact) <= chunk_size:
        return [compact] if compact else []

    chunks: list[str] = []
    start = 0
    step = max(1, chunk_size - overlap)
    while start < len(compact):
        piece = compact[start : start + chunk_size].strip()
        if piece:
            chunks.append(piece)
        if start + chunk_size >= len(compact):
            break
        start += step
    return chunks


def load_and_chunk_documents(
    docs_dir: Path,
    *,
    chunk_size: int = DEFAULT_CHUNK_SIZE_CHARS,
    overlap: int = DEFAULT_CHUNK_OVERLAP_CHARS,
) -> list[DocumentChunk]:
    """Load markdown/text docs from docs_dir, redact secrets, and split into attributed chunks."""
    if not docs_dir.exists():
        return []

    base = docs_dir.resolve()
    chunks: list[DocumentChunk] = []

    for path in sorted(base.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            continue
        resolved = path.resolve()
        if base not in resolved.parents:
            continue

        rel_path = resolved.relative_to(base).as_posix()
        raw_text = redact_secrets(resolved.read_text(encoding="utf-8", errors="replace"))
        if not raw_text.strip():
            continue

        metadata, body = _parse_frontmatter(raw_text, fallback_title=path.stem)
        doc_id = hashlib.sha256(rel_path.encode("utf-8")).hexdigest()[:12]
        sections = _split_by_headings(body, default_section=metadata["title"])

        chunk_idx = 0
        for section_title, section_body in sections:
            for piece in _chunk_text(section_body, chunk_size=chunk_size, overlap=overlap):
                chunk_idx += 1
                content_hash = hashlib.sha256(piece.encode("utf-8")).hexdigest()[:16]
                chunks.append(
                    DocumentChunk(
                        chunk_id=f"{doc_id}:{chunk_idx}",
                        doc_id=doc_id,
                        source_path=rel_path,
                        title=metadata["title"],
                        section=section_title,
                        service=metadata["service"],
                        doc_type=metadata["doc_type"],
                        date=metadata.get("date"),
                        content=piece,
                        content_hash=content_hash,
                    )
                )

    return chunks
