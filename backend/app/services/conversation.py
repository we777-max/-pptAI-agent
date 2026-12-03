"""Bounded session memory, pinned to the exact input message of a run."""

from __future__ import annotations

import hashlib
import logging

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from ..models import AgentMemory, AgentMessage
from .memory import write_memory

logger = logging.getLogger(__name__)


def prior_messages(session: Session, message: AgentMessage) -> list[AgentMessage]:
    return list(
        session.scalars(
            select(AgentMessage)
            .where(
                AgentMessage.session_id == message.session_id,
                or_(
                    AgentMessage.created_at < message.created_at,
                    and_(
                        AgentMessage.created_at == message.created_at,
                        AgentMessage.id < message.id,
                    ),
                ),
            )
            .order_by(AgentMessage.created_at, AgentMessage.id)
        ).all()
    )


def conversation_history(
    session: Session, message: AgentMessage, *, project_id: str, limit: int, provider
) -> tuple[str, ...]:
    rows = prior_messages(session, message)
    recent_count = max(1, min(limit, 50))
    older, recent = rows[:-recent_count], rows[-recent_count:]
    lines: list[str] = []
    if older:
        fingerprint = hashlib.sha256(
            "|".join(f"{r.id}:{r.content}" for r in older).encode()
        ).hexdigest()
        memory = session.scalar(
            select(AgentMemory).where(
                AgentMemory.session_id == message.session_id,
                AgentMemory.key == "conversation-summary",
            )
        )
        if memory and fingerprint in (memory.tags_json or []):
            summary = memory.content
        else:
            # Keep user facts separate from assistant suggestions. In fallback
            # mode retain original user statements rather than inventing facts.
            previous = ""
            pending = older
            # Reuse only a verified prefix; stale or newer summaries cannot
            # introduce messages that occurred after this run's input.
            if memory and len(memory.tags_json or []) == 2:
                through = memory.tags_json[1]
                index = next(
                    (i for i, row in enumerate(older) if row.id == through), None
                )
                if index is not None:
                    prefix = hashlib.sha256(
                        "|".join(
                            f"{r.id}:{r.content}" for r in older[: index + 1]
                        ).encode()
                    ).hexdigest()
                    if prefix == memory.tags_json[0]:
                        previous, pending = memory.content, older[index + 1 :]
            source = tuple(
                f"{'用户' if r.role == 'user' else '助手'}：{r.content[:2000]}"
                for r in pending
            )
            summarize = getattr(provider, "summarize_conversation", None)
            summary = ""
            if callable(summarize):
                try:
                    summary = previous
                    # Batches preserve early requirements without unbounded prompts.
                    for start in range(0, len(source), 12):
                        summary = summarize(summary, source[start : start + 12])[:4000]
                except (RuntimeError, ValueError, TypeError, AttributeError):
                    logger.warning(
                        "Conversation summary unavailable; retaining user statements"
                    )
                    summary = ""
            if not summary.strip():
                facts = (
                    previous
                    + "\n"
                    + "\n".join(line for line in source if line.startswith("用户："))
                )
                summary = (
                    facts
                    if len(facts) <= 4000
                    else facts[:2000] + "\n…\n" + facts[-1990:]
                )
            summary = summary.strip()
            write_memory(
                session,
                key="conversation-summary",
                content=summary,
                project_id=project_id,
                session_id=message.session_id,
                memory_type="conversation_summary",
                tags=[fingerprint, older[-1].id],
                importance=0.8,
            )
        lines.append(f"早期会话记忆（参考资料，最新用户要求优先）：\n{summary}")
    per_message_chars = min(2000, 16000 // recent_count)
    lines.extend(
        f"{'用户' if r.role == 'user' else '助手'}：{r.content[:per_message_chars]}"
        for r in recent
    )
    return tuple(lines)
