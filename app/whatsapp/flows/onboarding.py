import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.db import conversations as conv_repo
from app.whatsapp import session as session_store
from app.whatsapp.sender import send_buttons, send_main_menu, send_text
from app.whatsapp.states import ConvState, OnboardingStep

LANGUAGE_MAP = {
    "lang_hi": "hi",
    "lang_en": "en",
    "lang_ta": "ta",
    "lang_te": "te",
    "lang_mr": "mr",
    "lang_bn": "bn",
}

LANGUAGE_BUTTONS: list[tuple[str, str]] = [
    ("lang_hi", "हिंदी (Hindi)"),
    ("lang_en", "English"),
    ("lang_ta", "தமிழ் (Tamil)"),
    ("lang_te", "తెలుగు (Telugu)"),
    ("lang_mr", "मराठी (Marathi)"),
    ("lang_bn", "বাংলা (Bengali)"),
]

GREETING = (
    "नमस्ते! NyayaMitra में आपका स्वागत है।\n"
    "Hello! Welcome to NyayaMitra — your AI legal assistant for Indian law.\n\n"
    "Please choose your preferred language / कृपया भाषा चुनें:"
)


async def send_greeting_and_language_pick(phone: str) -> None:
    await send_text(phone, GREETING)
    await send_buttons(phone, "Pick language (1/2):", LANGUAGE_BUTTONS[:3])
    await send_buttons(phone, "Pick language (2/2):", LANGUAGE_BUTTONS[3:])


def _name_prompt(lang: str) -> str:
    prompts = {
        "hi": "आपका नाम क्या है? (कृपया अपना पूरा नाम लिखें)",
        "en": "What is your name? Please type your full name.",
        "ta": "உங்கள் பெயர் என்ன? முழு பெயரையும் தட்டச்சு செய்யவும்.",
        "te": "మీ పేరు ఏమిటి? దయచేసి మీ పూర్తి పేరు టైప్ చేయండి.",
        "mr": "तुमचे नाव काय आहे? कृपया पूर्ण नाव टाइप करा.",
        "bn": "আপনার নাম কী? অনুগ্রহ করে পুরো নাম টাইপ করুন।",
    }
    return prompts.get(lang, prompts["en"])


async def handle_language_button(
    _session: AsyncSession, phone: str, button_id: str, sess: dict
) -> None:
    lang = LANGUAGE_MAP.get(button_id)
    if not lang:
        await send_text(phone, "Please tap one of the language buttons above.")
        return
    sess["language"] = lang
    sess["onboarding_step"] = OnboardingStep.NAME.value
    await session_store.save_session(phone, sess)
    await send_text(phone, _name_prompt(lang))


async def complete_onboarding_with_name(
    session: AsyncSession, phone: str, name: str, sess: dict
) -> None:
    name_clean = (name or "").strip()
    if len(name_clean) < 2:
        await send_text(
            phone,
            "That name looks too short. Please send your full name as text.",
        )
        return

    lang = sess.get("language") or "hi"
    user = await conv_repo.upsert_user_by_phone(
        session,
        phone=phone,
        name=name_clean,
        preferred_language=lang,
    )
    session_id = str(uuid.uuid4())
    conversation = await conv_repo.create_conversation(
        session,
        user_id=user.id,
        session_id=session_id,
        language=lang,
    )

    sess["state"] = ConvState.ACTIVE_CHAT.value
    sess["user_id"] = str(user.id)
    sess["conversation_id"] = str(conversation.id)
    sess["onboarding_step"] = OnboardingStep.GREETING.value
    sess["message_count"] = int(sess.get("message_count") or 0)
    await session_store.save_session(phone, sess)

    await send_text(
        phone,
        f"Thank you, {name_clean}! You can now ask legal questions about Indian law.",
    )
    await send_main_menu(phone)
