import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

from redis.exceptions import LockNotOwnedError

from app.core.structured_log import log_event
from app.whatsapp.session import get_redis
from app.workers.errors import TransientTaskError

logger = logging.getLogger(__name__)


@asynccontextmanager
async def user_message_lock(phone: str) -> AsyncIterator[None]:
    r = await get_redis()
    lock = r.lock(
        f"wa:lock:{phone}",
        timeout=30,
        sleep=0.05,
        blocking=True,
        blocking_timeout=25,
    )
    try:
        await lock.acquire()
    except Exception as e:
        log_event(
            logger,
            "lock_acquire_failed",
            phone=phone,
            error=str(e),
            error_type=type(e).__name__,
        )
        raise TransientTaskError("lock_acquire_failed") from e
    try:
        yield
    finally:
        try:
            await lock.release()
        except LockNotOwnedError:
            log_event(logger, "lock_release_skipped", phone=phone, reason="not_owned")
        except Exception as e:
            log_event(
                logger,
                "lock_release_failed",
                phone=phone,
                error=str(e),
                error_type=type(e).__name__,
            )
