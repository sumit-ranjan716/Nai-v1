import hashlib
import hmac
import json
import logging
from typing import Any

import redis.asyncio as redis
from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse

from app.core.config import get_settings
from app.core.structured_log import log_event
from app.workers.tasks import process_whatsapp_message

logger = logging.getLogger(__name__)
router = APIRouter(tags=["whatsapp"])
_settings = get_settings()

_redis: redis.Redis | None = None


async def _redis() -> redis.Redis:
    global _redis
    if _redis is None:
        _redis = redis.from_url(_settings.redis_url, encoding="utf-8", decode_responses=True)
    return _redis


def _verify_meta_signature(raw_body: bytes, signature_header: str | None) -> bool:
    if not _settings.wa_app_secret:
        return True
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    digest = hmac.new(
        _settings.wa_app_secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    expected = f"sha256={digest}"
    return hmac.compare_digest(expected, signature_header)


def extract_inbound_message(body: dict[str, Any]) -> dict[str, Any] | None:
    try:
        entry = body["entry"][0]
        changes = entry["changes"][0]
        value = changes["value"]
        messages = value.get("messages")
        if not messages:
            return None
        msg = messages[0]
        from_phone = msg["from"]
        msg_id = msg["id"]
        msg_type = msg.get("type")
        if msg_type == "text":
            text = msg["text"]["body"]
            return {
                "from_phone": from_phone,
                "message_id": msg_id,
                "text": text,
                "button_id": None,
            }
        if msg_type == "interactive":
            inter = msg["interactive"]
            if inter.get("type") == "button_reply":
                br = inter["button_reply"]
                return {
                    "from_phone": from_phone,
                    "message_id": msg_id,
                    "text": None,
                    "button_id": br["id"],
                    "button_title": br.get("title"),
                }
        return None
    except (KeyError, IndexError, TypeError):
        return None


@router.get("/webhook/whatsapp")
async def verify_webhook(
    hub_mode: str | None = Query(None, alias="hub.mode"),
    hub_verify_token: str | None = Query(None, alias="hub.verify_token"),
    hub_challenge: str | None = Query(None, alias="hub.challenge"),
) -> Response:
    if hub_mode == "subscribe" and hub_verify_token == _settings.wa_verify_token:
        if hub_challenge:
            return Response(content=hub_challenge, media_type="text/plain")
    raise HTTPException(status_code=403, detail="Verification failed")


@router.post("/webhook/whatsapp")
async def receive_webhook(request: Request) -> JSONResponse:
    raw = await request.body()
    sig = request.headers.get("X-Hub-Signature-256")
    if not _verify_meta_signature(raw, sig):
        raise HTTPException(status_code=403, detail="Invalid signature")

    try:
        body = json.loads(raw.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise HTTPException(status_code=400, detail="Invalid JSON")

    if body.get("object") != "whatsapp_business_account":
        return JSONResponse({"status": "ignored"})

    extracted = extract_inbound_message(body)
    if not extracted:
        return JSONResponse({"status": "ignored"})

    msg_id = extracted["message_id"]
    from_phone = extracted.get("from_phone") or ""
    log_event(logger, "webhook_received", message_id=msg_id, from_phone=from_phone)

    try:
        r = await _redis()
        dedup_key = f"wa:dedup:{msg_id}"
        was_set = await r.set(dedup_key, "1", nx=True, ex=_settings.dedup_ttl_seconds)
    except Exception as e:
        log_event(
            logger,
            "webhook_received",
            message_id=msg_id,
            status="redis_error",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise HTTPException(status_code=503, detail="Service unavailable")

    if not was_set:
        log_event(logger, "duplicate_detected", message_id=msg_id, from_phone=from_phone)
        return JSONResponse({"status": "duplicate"})

    try:
        process_whatsapp_message.delay(extracted)
    except Exception as e:
        log_event(
            logger,
            "webhook_enqueue_failed",
            message_id=msg_id,
            error=str(e),
            error_type=type(e).__name__,
        )
        raise HTTPException(status_code=503, detail="Service unavailable")

    return JSONResponse({"status": "queued"})
