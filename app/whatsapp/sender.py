import logging

import httpx

from app.core.config import get_settings
from app.core.structured_log import log_event

_settings = get_settings()
logger = logging.getLogger(__name__)

WA_GRAPH_API = "https://graph.facebook.com/v19.0"
TEXT_MAX = 4000
BUTTON_TITLE_MAX = 20


def _truncate_title(title: str) -> str:
    t = title.strip()
    if len(t) <= BUTTON_TITLE_MAX:
        return t
    return t[: BUTTON_TITLE_MAX - 1] + "…"


def _chunk_text(text: str, chunk_size: int = TEXT_MAX) -> list[str]:
    if not text:
        return []
    return [text[i : i + chunk_size] for i in range(0, len(text), chunk_size)]


async def _post_json(payload: dict) -> httpx.Response:
    url = f"{WA_GRAPH_API}/{_settings.wa_phone_number_id}/messages"
    headers = {
        "Authorization": f"Bearer {_settings.wa_access_token}",
        "Content-Type": "application/json",
    }
    last_exc: BaseException | None = None
    for attempt in range(2):
        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                r = await client.post(url, json=payload, headers=headers)
                r.raise_for_status()
                log_event(
                    logger,
                    "message_sent",
                    attempt=attempt,
                    to=payload.get("to"),
                    msg_type=payload.get("type"),
                )
                return r
        except Exception as e:
            last_exc = e
            log_event(
                logger,
                "message_send_failed",
                attempt=attempt,
                to=payload.get("to"),
                msg_type=payload.get("type"),
                error=str(e),
                error_type=type(e).__name__,
            )
            if attempt == 0:
                continue
            log_event(
                logger,
                "message_send_failed",
                attempt="final",
                to=payload.get("to"),
                error=str(last_exc),
                error_type=type(last_exc).__name__ if last_exc else "NoneType",
            )
            if last_exc:
                logger.exception("WhatsApp send failed after retry")
            raise


async def send_text(to: str, body: str) -> None:
    for part in _chunk_text(body):
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to,
            "type": "text",
            "text": {"preview_url": False, "body": part},
        }
        await _post_json(payload)


async def send_buttons(
    to: str,
    body: str,
    buttons: list[tuple[str, str]],
    *,
    header_text: str | None = None,
    footer_text: str | None = None,
) -> None:
    if not buttons:
        return
    chunks: list[list[tuple[str, str]]] = []
    for i in range(0, len(buttons), 3):
        chunks.append(buttons[i : i + 3])

    for idx, group in enumerate(chunks):
        text_body = body if idx == 0 else "More options:"
        interactive: dict = {
            "type": "button",
            "body": {"text": text_body[:1024]},
            "action": {
                "buttons": [
                    {
                        "type": "reply",
                        "reply": {
                            "id": bid,
                            "title": _truncate_title(title),
                        },
                    }
                    for bid, title in group
                ]
            },
        }
        if header_text and idx == 0:
            interactive["header"] = {"type": "text", "text": header_text[:60]}
        if footer_text and idx == 0:
            interactive["footer"] = {"text": footer_text[:60]}
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to,
            "type": "interactive",
            "interactive": interactive,
        }
        await _post_json(payload)


MAIN_MENU_BUTTONS: list[tuple[str, str]] = [
    ("legal_qa", "⚖️ Legal Help"),
    ("gen_doc", "📄 Get Document"),
    ("find_lawyer", "👨‍⚖️ Find Lawyer"),
]


async def send_main_menu(to: str) -> None:
    await send_buttons(to, "Main menu — choose an option:", MAIN_MENU_BUTTONS)
