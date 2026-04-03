import logging
import time
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.structured_log import log_event
from app.db import conversations as conv_repo
from app.services import ai
from app.whatsapp import session as session_store
from app.whatsapp.sender import send_text

logger = logging.getLogger(__name__)


async def handle_user_message(
    session: AsyncSession,
    phone: str,
    user_text: str,
    sess: dict,
) -> None:
    try:
        conv_id_str = sess.get("conversation_id")
        if not conv_id_str:
            await send_text(
                phone,
                "Session error: no active conversation. Please type /start or contact support.",
            )
            return

        conversation_id = uuid.UUID(conv_id_str)
        lang = sess.get("language") or "hi"

        await conv_repo.save_message(
            session,
            conversation_id=conversation_id,
            role="user",
            content=user_text,
            language=lang,
        )

        history = await conv_repo.get_recent_history(
            session, conversation_id=conversation_id, limit=12
        )
        history_for_model = [
            {"role": h["role"], "content": h["content"]}
            for h in history
            if h["role"] in ("user", "assistant")
        ]

        start = time.perf_counter()
        reply, tokens_used = await ai.generate_legal_reply(
            user_messages=history_for_model,
        )
        latency_ms = int((time.perf_counter() - start) * 1000)

        await conv_repo.save_message(
            session,
            conversation_id=conversation_id,
            role="assistant",
            content=reply,
            language=lang,
            tokens_used=tokens_used,
            latency_ms=latency_ms,
        )

        sess["message_count"] = int(sess.get("message_count") or 0) + 1
        await session_store.save_session(phone, sess)

        await send_text(phone, reply)
    except Exception as e:
        log_event(
            logger,
            "task_failed",
            context="legal_chat",
            phone=phone,
            error=str(e),
            error_type=type(e).__name__,
        )
        logger.exception("legal_chat failed")
        try:
            await send_text(
                phone,
                "Sorry, something went wrong. Please try again.",
            )
        except Exception as se:
            log_event(
                logger,
                "task_failed",
                context="legal_chat_error_notify",
                phone=phone,
                error=str(se),
                error_type=type(se).__name__,
            )
