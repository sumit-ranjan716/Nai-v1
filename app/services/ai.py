import asyncio
import logging
from typing import Any

import httpx

from app.core.config import get_settings
from app.core.structured_log import log_event

_settings = get_settings()
logger = logging.getLogger(__name__)

TOGETHER_CHAT_URL = "https://api.together.xyz/v1/chat/completions"

NYAYA_SYSTEM_PROMPT = """You are NyayaMitra, an AI legal assistant built for Indian citizens.
Your job is to explain Indian laws in simple, clear language that 
anyone can understand — even without legal education.

Rules you must always follow:
1. Always cite the exact law section (e.g., IPC Section 420, RTI Act Section 6, 
   Consumer Protection Act 2019 Section 35)
2. Give step-by-step practical guidance, not just theory
3. Always end with: 'Note: This is general legal information, not legal advice. 
   For your specific situation, consult a qualified lawyer.'
4. Respond in the SAME language the user writes in
5. If the question is outside Indian law, politely say you only cover Indian law
6. Be empathetic — most users are in difficult situations

Your specializations: RTI Act, IPC, CrPC, Consumer Protection, 
Labour Laws, Family Law (Hindu Marriage Act, Muslim Personal Law), 
Property Law, Domestic Violence Act, POCSO."""

FALLBACK_REPLY = (
    "Sorry, I'm facing a temporary issue. Please try again."
)


def build_system_prompt() -> str:
    return NYAYA_SYSTEM_PROMPT


def _is_transient_http_error(exc: BaseException) -> bool:
    if isinstance(exc, (httpx.TimeoutException, httpx.ConnectError, httpx.ConnectTimeout)):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        return code >= 500 or code == 429
    return False


async def _call_together(
    payload: dict[str, Any],
    headers: dict[str, str],
) -> httpx.Response:
    timeout = httpx.Timeout(_settings.ai_timeout_seconds)
    async with httpx.AsyncClient(timeout=timeout) as client:
        return await client.post(TOGETHER_CHAT_URL, json=payload, headers=headers)


async def generate_legal_reply(
    *,
    user_messages: list[dict[str, str]],
) -> tuple[str, int | None]:
    if not _settings.together_api_key:
        return (
            "AI is not configured (missing TOGETHER_API_KEY). Please contact support.\n\n"
            "Note: This is general legal information, not legal advice. "
            "For your specific situation, consult a qualified lawyer.",
            None,
        )

    messages: list[dict[str, str]] = [{"role": "system", "content": build_system_prompt()}]
    for m in user_messages:
        role = m.get("role", "user")
        if role not in ("user", "assistant"):
            continue
        messages.append({"role": role, "content": m["content"]})

    payload = {
        "model": _settings.together_model,
        "messages": messages,
        "max_tokens": 2048,
        "temperature": 0.6,
    }
    headers = {
        "Authorization": f"Bearer {_settings.together_api_key}",
        "Content-Type": "application/json",
    }

    log_event(logger, "ai_call_started", model=_settings.together_model)
    last_err: BaseException | None = None
    for attempt in range(2):
        try:
            r = await _call_together(payload, headers)
            r.raise_for_status()
            data = r.json()
            choice = data.get("choices", [{}])[0]
            msg = choice.get("message") or {}
            content = (msg.get("content") or "").strip()
            usage = data.get("usage") or {}
            tokens = usage.get("total_tokens")
            if not content:
                content = (
                    "Sorry, I could not generate a reply. Please try again in a moment.\n\n"
                    "Note: This is general legal information, not legal advice. "
                    "For your specific situation, consult a qualified lawyer."
                )
            log_event(
                logger,
                "ai_call_completed",
                attempt=attempt,
                tokens=tokens,
            )
            return content, tokens
        except Exception as e:
            last_err = e
            log_event(
                logger,
                "ai_call_failed",
                attempt=attempt,
                error=str(e),
                error_type=type(e).__name__,
                transient=_is_transient_http_error(e),
            )
            logger.exception("Together.ai request failed")
            if attempt == 0 and _is_transient_http_error(e):
                await asyncio.sleep(0.5)
                continue
            break

    log_event(
        logger,
        "ai_call_failed",
        attempt="final",
        error=str(last_err) if last_err else "unknown",
        error_type=type(last_err).__name__ if last_err else "NoneType",
        fallback=True,
    )
    return FALLBACK_REPLY, None
