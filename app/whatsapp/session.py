import json
from typing import Any

import redis.asyncio as redis

from app.core.config import get_settings
from app.whatsapp.states import ConvState, OnboardingStep

_settings = get_settings()

_redis: redis.Redis | None = None


async def get_redis() -> redis.Redis:
    global _redis
    if _redis is None:
        _redis = redis.from_url(
            _settings.redis_url,
            encoding="utf-8",
            decode_responses=True,
        )
    return _redis


def session_key(phone: str) -> str:
    return f"nyayamitra:session:{phone}"


def default_session(phone: str) -> dict[str, Any]:
    return {
        "phone": phone,
        "state": ConvState.NEW.value,
        "language": "hi",
        "conversation_id": None,
        "message_count": 0,
        "user_id": None,
        "onboarding_step": OnboardingStep.GREETING.value,
    }


async def get_session(phone: str) -> dict[str, Any]:
    r = await get_redis()
    raw = await r.get(session_key(phone))
    if not raw:
        return default_session(phone)
    data = json.loads(raw)
    merged = default_session(phone)
    merged.update(data)
    return merged


async def save_session(phone: str, data: dict[str, Any]) -> None:
    r = await get_redis()
    data["phone"] = phone
    await r.setex(
        session_key(phone),
        _settings.session_ttl_seconds,
        json.dumps(data),
    )


async def delete_session(phone: str) -> None:
    r = await get_redis()
    await r.delete(session_key(phone))
