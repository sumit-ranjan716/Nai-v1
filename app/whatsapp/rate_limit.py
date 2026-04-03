import logging
from datetime import datetime, timedelta, timezone

from app.core.config import get_settings
from app.core.structured_log import log_event

logger = logging.getLogger(__name__)
_settings = get_settings()


def _utc_date_key() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _seconds_until_midnight_utc() -> int:
    now = datetime.now(timezone.utc)
    tomorrow = (now + timedelta(days=1)).replace(
        hour=0, minute=0, second=0, microsecond=0, tzinfo=timezone.utc
    )
    return max(1, int((tomorrow - now).total_seconds()))


def rate_limit_key(phone: str, date_key: str) -> str:
    return f"wa:rl:{phone}:{date_key}"


def rate_limit_message() -> str:
    n = _settings.rate_limit_messages_per_day
    return (
        f"Sorry, you have reached the daily limit of {n} messages. "
        "Please try again tomorrow."
    )


async def is_over_daily_limit(r, phone: str) -> tuple[bool, int]:
    try:
        date_key = _utc_date_key()
        key = rate_limit_key(phone, date_key)
        raw = await r.get(key)
        current = int(raw or 0)
        limit = _settings.rate_limit_messages_per_day
        return (current >= limit, current)
    except Exception as e:
        log_event(
            logger,
            "rate_limit_read_failed",
            phone=phone,
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


async def record_processed_message_idempotent(r, phone: str, message_id: str) -> None:
    try:
        idem_key = f"wa:rl_incd:{message_id}"
        ok = await r.set(idem_key, "1", nx=True, ex=86400)
        if not ok:
            return
        date_key = _utc_date_key()
        key = rate_limit_key(phone, date_key)
        n = await r.incr(key)
        if n == 1:
            await r.expire(key, _seconds_until_midnight_utc())
    except Exception as e:
        log_event(
            logger,
            "rate_limit_record_failed",
            phone=phone,
            message_id=message_id,
            error=str(e),
            error_type=type(e).__name__,
        )
        raise
