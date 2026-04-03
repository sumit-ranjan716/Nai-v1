import uuid
from datetime import datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Conversation, Message, User


async def upsert_user_by_phone(
    session: AsyncSession,
    *,
    phone: str,
    name: str | None = None,
    preferred_language: str | None = None,
) -> User:
    result = await session.execute(select(User).where(User.phone == phone))
    user = result.scalar_one_or_none()
    if user is None:
        user = User(
            phone=phone,
            name=name,
            preferred_language=preferred_language or "hi",
        )
        session.add(user)
        await session.flush()
    else:
        if name is not None:
            user.name = name
        if preferred_language is not None:
            user.preferred_language = preferred_language
        await session.flush()
    return user


async def create_conversation(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    session_id: str,
    language: str | None,
) -> Conversation:
    conv = Conversation(
        user_id=user_id,
        session_id=session_id,
        channel="whatsapp",
        language=language,
        status="active",
        total_messages=0,
    )
    session.add(conv)
    await session.flush()
    return conv


async def increment_conversation_message_count(
    session: AsyncSession, conversation_id: uuid.UUID
) -> None:
    await session.execute(
        update(Conversation)
        .where(Conversation.id == conversation_id)
        .values(
            total_messages=Conversation.total_messages + 1,
            updated_at=datetime.now(timezone.utc),
        )
    )


async def save_message(
    session: AsyncSession,
    *,
    conversation_id: uuid.UUID,
    role: str,
    content: str,
    language: str | None = None,
    tokens_used: int | None = None,
    latency_ms: int | None = None,
) -> Message:
    msg = Message(
        conversation_id=conversation_id,
        role=role,
        content=content,
        language=language,
        tokens_used=tokens_used,
        latency_ms=latency_ms,
    )
    session.add(msg)
    await session.flush()
    await increment_conversation_message_count(session, conversation_id)
    return msg


async def get_recent_history(
    session: AsyncSession,
    *,
    conversation_id: uuid.UUID,
    limit: int = 20,
) -> list[dict[str, str]]:
    q = (
        select(Message.role, Message.content)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.desc())
        .limit(limit)
    )
    result = await session.execute(q)
    rows = list(result.all())
    rows.reverse()
    return [{"role": r[0], "content": r[1]} for r in rows]
