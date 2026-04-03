from sqlalchemy.ext.asyncio import AsyncSession

from app.whatsapp import session as session_store
from app.whatsapp.flows import legal_chat, onboarding
from app.whatsapp.sender import send_main_menu as _send_main_menu
from app.whatsapp.sender import send_text
from app.whatsapp.states import ConvState, OnboardingStep


async def send_main_menu(phone: str) -> None:
    await _send_main_menu(phone)


async def handle_incoming(
    session: AsyncSession,
    *,
    from_phone: str,
    text: str | None,
    button_id: str | None,
) -> None:
    phone = from_phone.strip()
    sess = await session_store.get_session(phone)
    state = sess.get("state") or ConvState.NEW.value
    step = sess.get("onboarding_step") or OnboardingStep.GREETING.value

    if button_id:
        await _handle_button(session, phone, sess, state, step, button_id)
        return

    if state == ConvState.NEW.value:
        await onboarding.send_greeting_and_language_pick(phone)
        sess["state"] = ConvState.ONBOARDING.value
        sess["onboarding_step"] = OnboardingStep.AWAIT_LANG.value
        await session_store.save_session(phone, sess)
        return

    if state == ConvState.ONBOARDING.value:
        if step == OnboardingStep.AWAIT_LANG.value:
            await send_text(
                phone,
                "Please choose your language using the buttons above (तल के बटन से भाषा चुनें).",
            )
            return
        if step == OnboardingStep.NAME.value:
            if text:
                await onboarding.complete_onboarding_with_name(session, phone, text, sess)
            else:
                await send_text(phone, "Please type your name as a text message.")
            return
        await send_text(phone, "Welcome back. Let us continue setup.")
        return

    if state == ConvState.ACTIVE_CHAT.value:
        if not text:
            await send_text(phone, "Please send a text message with your legal question.")
            return
        await legal_chat.handle_user_message(session, phone, text, sess)
        return

    await send_text(phone, "Session reset. Send any message to start again.")


async def _handle_button(
    session: AsyncSession,
    phone: str,
    sess: dict,
    state: str,
    step: str,
    button_id: str,
) -> None:
    if button_id.startswith("lang_"):
        if state == ConvState.ONBOARDING.value and step == OnboardingStep.AWAIT_LANG.value:
            await onboarding.handle_language_button(session, phone, button_id, sess)
        else:
            await send_text(phone, "Language is already set. Continue in the chat.")
        return

    if button_id in ("legal_qa", "gen_doc", "find_lawyer"):
        if state != ConvState.ACTIVE_CHAT.value:
            await send_text(phone, "Please finish onboarding first.")
            return
        if button_id == "legal_qa":
            await send_text(
                phone,
                "⚖️ Legal Help: type your question about Indian law below. "
                "I will answer in the same language you use.",
            )
        elif button_id == "gen_doc":
            await send_text(
                phone,
                "📄 Document generation is not available yet in this beta. "
                "Please describe what you need as a legal question for now.",
            )
        else:
            await send_text(
                phone,
                "👨‍⚖️ Lawyer marketplace is coming soon. "
                "For now, ask your legal question here and I will share general guidance under Indian law.",
            )
        return

    await send_text(phone, "Sorry, I did not understand that selection. Try the menu below.")
    if state == ConvState.ACTIVE_CHAT.value:
        await send_main_menu(phone)
