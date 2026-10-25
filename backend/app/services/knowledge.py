from __future__ import annotations

import math
import re
from collections import Counter

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..models import KnowledgeChunk, KnowledgeDocument


def tokenize(text: str) -> list[str]:
    normalized = text.lower()
    latin = re.findall(r"[a-z0-9][a-z0-9_+-]{1,}", normalized)
    cjk_runs = re.findall(r"[\u3400-\u9fff]+", normalized)
    cjk: list[str] = []
    for run in cjk_runs:
        cjk.extend(run[index : index + 2] for index in range(max(1, len(run) - 1)))
        if len(run) <= 2:
            cjk.append(run)
    return [item for item in latin + cjk if item.strip()]


def chunk_text(text: str, *, size: int = 800, overlap: int = 120) -> list[str]:
    clean = re.sub(r"\r\n?", "\n", text).strip()
    if not clean:
        return []
    size = max(200, size)
    overlap = min(max(0, overlap), size // 2)
    chunks: list[str] = []
    start = 0
    while start < len(clean):
        end = min(len(clean), start + size)
        if end < len(clean):
            boundary = max(
                clean.rfind("\n", start + size // 2, end),
                clean.rfind("。", start + size // 2, end),
            )
            if boundary > start:
                end = boundary + 1
        value = clean[start:end].strip()
        if value:
            chunks.append(value)
        if end >= len(clean):
            break
        start = max(start + 1, end - overlap)
    return chunks


def create_document(
    session: Session,
    *,
    title: str,
    content: str,
    project_id: str | None = None,
    source_type: str = "text",
    source_name: str | None = None,
    metadata: dict | None = None,
    chunk_chars: int = 800,
    chunk_overlap: int = 120,
) -> KnowledgeDocument:
    document = KnowledgeDocument(
        project_id=project_id,
        title=title.strip(),
        source_type=source_type,
        source_name=source_name,
        content=content.strip(),
        metadata_json=metadata or {},
        status="indexing",
    )
    session.add(document)
    session.flush()
    for index, value in enumerate(
        chunk_text(document.content, size=chunk_chars, overlap=chunk_overlap)
    ):
        terms = [term for term, _ in Counter(tokenize(value)).most_common(40)]
        session.add(
            KnowledgeChunk(
                document_id=document.id,
                chunk_index=index,
                content=value,
                keywords_json=terms,
                char_count=len(value),
            )
        )
    document.status = "ready"
    session.commit()
    session.refresh(document)
    return document


def search_knowledge(
    session: Session,
    query: str,
    *,
    project_id: str | None = None,
    limit: int = 6,
) -> list[dict]:
    terms = tokenize(query)
    if not terms:
        return []
    statement = (
        select(KnowledgeChunk, KnowledgeDocument)
        .join(KnowledgeDocument, KnowledgeDocument.id == KnowledgeChunk.document_id)
        .where(KnowledgeDocument.status == "ready")
    )
    if project_id:
        statement = statement.where(
            or_(
                KnowledgeDocument.project_id == project_id,
                KnowledgeDocument.project_id.is_(None),
            )
        )
    rows = session.execute(statement).all()
    query_counts = Counter(terms)
    scored: list[dict] = []
    for chunk, document in rows:
        chunk_counts = Counter(tokenize(chunk.content))
        overlap = sum(
            min(count, chunk_counts.get(term, 0))
            for term, count in query_counts.items()
        )
        if overlap <= 0:
            continue
        coverage = overlap / max(1, sum(query_counts.values()))
        density = overlap / max(8, math.sqrt(max(1, len(chunk_counts))))
        title_bonus = (
            0.25
            if any(term in tokenize(document.title) for term in query_counts)
            else 0.0
        )
        score = round(coverage * 0.75 + min(0.25, density) + title_bonus, 4)
        scored.append(
            {
                "id": chunk.id,
                "title": document.title,
                "content": chunk.content,
                "score": score,
                "source": document.source_name or document.source_type,
                "metadata": {
                    **(document.metadata_json or {}),
                    "document_id": document.id,
                    "chunk_index": chunk.chunk_index,
                },
            }
        )
    return sorted(scored, key=lambda item: (-item["score"], item["title"]))[
        : max(1, limit)
    ]
