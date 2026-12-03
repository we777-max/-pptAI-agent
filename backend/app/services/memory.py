from __future__ import annotations

import hashlib

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from ..clock import utcnow
from ..models import AgentMemory
from .knowledge import tokenize


def write_memory(
    session: Session,
    *,
    key: str,
    content: str,
    project_id: str | None = None,
    session_id: str | None = None,
    memory_type: str = "fact",
    tags: list[str] | None = None,
    importance: float = 0.5,
) -> AgentMemory:
    statement = select(AgentMemory).where(AgentMemory.key == key)
    if session_id:
        statement = statement.where(AgentMemory.session_id == session_id)
    elif project_id:
        statement = statement.where(
            AgentMemory.project_id == project_id, AgentMemory.session_id.is_(None)
        )
    else:
        statement = statement.where(
            AgentMemory.project_id.is_(None), AgentMemory.session_id.is_(None)
        )
    memory = session.scalar(statement)
    if memory is None:
        memory = AgentMemory(key=key, project_id=project_id, session_id=session_id)
        session.add(memory)
    memory.content = content.strip()
    memory.memory_type = memory_type
    memory.tags_json = tags or []
    memory.importance = importance
    session.commit()
    session.refresh(memory)
    return memory


def search_memories(
    session: Session,
    query: str,
    *,
    project_id: str | None = None,
    session_id: str | None = None,
    limit: int = 5,
) -> list[dict]:
    statement = select(AgentMemory)
    scopes = [and_(AgentMemory.project_id.is_(None), AgentMemory.session_id.is_(None))]
    if project_id:
        scopes.append(and_(AgentMemory.project_id == project_id, AgentMemory.session_id.is_(None)))
    if session_id:
        scopes.append(AgentMemory.session_id == session_id)
    statement = statement.where(or_(*scopes), AgentMemory.memory_type != "conversation_summary")
    query_terms = set(tokenize(query))
    results: list[tuple[float, AgentMemory]] = []
    for memory in session.scalars(statement).all():
        terms = set(
            tokenize(
                f"{memory.key} {memory.content} {' '.join(memory.tags_json or [])}"
            )
        )
        overlap = len(query_terms & terms)
        if query_terms and overlap == 0:
            continue
        score = (overlap / max(1, len(query_terms))) * 0.8 + float(
            memory.importance
        ) * 0.2
        results.append((score, memory))
    selected = sorted(results, key=lambda item: (-item[0], item[1].key))[
        : max(1, limit)
    ]
    now = utcnow()
    payload: list[dict] = []
    for score, memory in selected:
        memory.last_accessed_at = now
        payload.append(
            {
                "id": memory.id,
                "title": memory.key,
                "content": memory.content,
                "score": round(score, 4),
                "source": memory.memory_type,
                "metadata": {
                    "tags": memory.tags_json or [],
                    "importance": memory.importance,
                },
            }
        )
    if selected:
        session.commit()
    return payload


def maybe_remember_user_preference(
    session: Session,
    *,
    text: str,
    project_id: str,
    session_id: str,
) -> AgentMemory | None:
    markers = ("记住", "以后都", "我喜欢", "我偏好", "固定用", "不要再")
    if not any(marker in text for marker in markers):
        return None
    normalized = " ".join(text.strip().split())[:2000]
    key = f"user-preference-{hashlib.sha256(normalized.encode()).hexdigest()[:20]}"
    return write_memory(
        session,
        key=key,
        content=normalized,
        project_id=project_id,
        session_id=session_id,
        memory_type="preference",
        tags=["user_explicit"],
        importance=0.9,
    )
