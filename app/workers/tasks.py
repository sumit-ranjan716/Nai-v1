import logging

from asgiref.sync import async_to_sync
from celery.exceptions import Retry
from sqlalchemy.exc import DBAPIError, OperationalError

from app.core.structured_log import log_event
from app.db.database import AsyncSessionLocal
from app.whatsapp.locks import user_message_lock
from app.whatsapp.rate_limit import is_over_daily_limit, rate_limit_message, record_processed_message_idempotent
from app.whatsapp.router import handle_incoming
from app.whatsapp.sender import send_text
from app.whatsapp.session import get_redis
from app.workers.celery_app import celery_app
from app.workers.errors import NonRetryableTaskError, TransientTaskError

logger = logging.getLogger(__name__)


async def _run_message_pipeline(payload: dict) -> None:
    from_phone = (payload.get("from_phone") or "").strip()
    text = payload.get("text")
    button_id = payload.get("button_id")
    message_id = payload.get("message_id") or ""

    try:
        r = await get_redis()
    except Exception as e:
        log_event(
            logger,
            "task_failed",
            stage="redis_connect",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise TransientTaskError("redis_unavailable") from e

    async with user_message_lock(from_phone):
        try:
            over, _current = await is_over_daily_limit(r, from_phone)
        except Exception as e:
            raise TransientTaskError("rate_limit_read_failed") from e

        if over:
            try:
                await send_text(from_phone, rate_limit_message())
            except Exception as e:
                log_event(
                    logger,
                    "task_failed",
                    stage="rate_limit_notify",
                    error=str(e),
                    error_type=type(e).__name__,
                )
            return

        async with AsyncSessionLocal() as session:
            try:
                await handle_incoming(
                    session,
                    from_phone=from_phone,
                    text=text,
                    button_id=button_id,
                )
                await session.commit()
            except (OperationalError, DBAPIError) as e:
                await session.rollback()
                log_event(
                    logger,
                    "task_failed",
                    stage="db",
                    error=str(e),
                    error_type=type(e).__name__,
                )
                raise TransientTaskError("db_transient") from e
            except Exception as e:
                await session.rollback()
                log_event(
                    logger,
                    "task_failed",
                    stage="handler",
                    error=str(e),
                    error_type=type(e).__name__,
                )
                logger.exception("Handler pipeline failed")
                try:
                    await send_text(
                        from_phone,
                        "Sorry, something went wrong. Please try again.",
                    )
                except Exception as se:
                    log_event(
                        logger,
                        "task_failed",
                        stage="error_notify_send",
                        error=str(se),
                        error_type=type(se).__name__,
                    )
                return

        try:
            await record_processed_message_idempotent(r, from_phone, message_id)
        except Exception as e:
            log_event(
                logger,
                "task_failed",
                stage="rate_limit_record",
                error=str(e),
                error_type=type(e).__name__,
            )


@celery_app.task(
    bind=True,
    name="app.workers.tasks.process_whatsapp_message",
    max_retries=3,
)
def process_whatsapp_message(self, payload: dict) -> None:
    message_id = payload.get("message_id") or ""
    from_phone = (payload.get("from_phone") or "").strip()
    log_event(
        logger,
        "task_started",
        message_id=message_id,
        from_phone=from_phone,
    )
    try:
        if not from_phone:
            raise NonRetryableTaskError("missing from_phone")
        if not message_id:
            raise NonRetryableTaskError("missing message_id")
        async_to_sync(_run_message_pipeline)(payload)
        log_event(
            logger,
            "task_completed",
            message_id=message_id,
            from_phone=from_phone,
        )
    except NonRetryableTaskError as e:
        log_event(
            logger,
            "task_completed",
            message_id=message_id,
            status="non_retryable",
            reason=str(e),
        )
    except TransientTaskError as e:
        log_event(
            logger,
            "task_failed",
            message_id=message_id,
            error=str(e),
            error_type=type(e).__name__,
            retries=self.request.retries,
        )
        if self.request.retries >= self.max_retries:
            log_event(
                logger,
                "task_completed",
                message_id=message_id,
                status="max_retries_exceeded",
            )
            return
        raise self.retry(exc=e, countdown=5 * (2 ** self.request.retries))
    except Retry:
        raise
    except Exception as e:
        log_event(
            logger,
            "task_failed",
            message_id=message_id,
            error=str(e),
            error_type=type(e).__name__,
            retries=getattr(self.request, "retries", 0),
        )
        logger.exception("Unhandled Celery task error")
