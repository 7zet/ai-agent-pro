from aiogram import F, Router
from aiogram.filters import Command
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.states import SettingsInput
from app.bot.utils import safe_answer, safe_edit
from app.config import Settings
from app.db.models import User
from app.i18n import Translator
from app.services import timeutil
from app.services import users as user_service

router = Router(name="settings")
router.message.filter(F.chat.type == "private")

LANG_LABELS = {"uz": "🇺🇿 O'zbekcha", "ru": "🇷🇺 Русский", "en": "🇬🇧 English"}
TZ_PRESETS = ["Asia/Tashkent", "Asia/Almaty", "Europe/Moscow", "Europe/Istanbul", "Asia/Dubai", "UTC"]


class SetCb(CallbackData, prefix="st"):
    action: str
    value: str = ""


def panel(user: User, _: Translator) -> tuple[str, InlineKeyboardMarkup]:
    def flag(v: bool) -> str:
        return _("on") if v else _("off")

    quiet = f"{user.quiet_start}–{user.quiet_end}" if user.quiet_start and user.quiet_end else _("off")
    text = _(
        "settings.title",
        lang=LANG_LABELS.get(user.language, user.language),
        tz=user.timezone,
        voice=flag(user.voice_enabled),
        call=flag(user.call_enabled),
        quiet=quiet,
        urgent=flag(user.quiet_allow_urgent),
        digest=user.digest_time or _("off"),
    )
    kb = InlineKeyboardBuilder()
    kb.button(text=_("settings.btn.lang"), callback_data=SetCb(action="lang"))
    kb.button(text=_("settings.btn.tz"), callback_data=SetCb(action="tz"))
    kb.button(text=_("settings.btn.voice"), callback_data=SetCb(action="voice"))
    kb.button(text=_("settings.btn.call"), callback_data=SetCb(action="call"))
    kb.button(text=_("settings.btn.quiet"), callback_data=SetCb(action="quiet"))
    kb.button(text=_("settings.btn.urgent"), callback_data=SetCb(action="urgent"))
    kb.button(text=_("settings.btn.digest"), callback_data=SetCb(action="digest"))
    kb.adjust(2)
    return text, kb.as_markup()


@router.message(Command("settings"))
async def cmd_settings(message: Message, state: FSMContext, user: User, _: Translator) -> None:
    await state.clear()
    text, markup = panel(user, _)
    await message.answer(text, reply_markup=markup)


@router.callback_query(SetCb.filter(F.action == "lang"))
async def cb_lang(call: CallbackQuery, callback_data: SetCb, session: AsyncSession, user: User, _: Translator) -> None:
    if callback_data.value in LANG_LABELS:
        await user_service.update_settings(session, user, language=callback_data.value)
        _ = Translator(user.language)
        text, markup = panel(user, _)
        await safe_edit(call, text, markup)
        await safe_answer(call, _("settings.saved"))
        return
    kb = InlineKeyboardBuilder()
    for code, label in LANG_LABELS.items():
        kb.button(text=label, callback_data=SetCb(action="lang", value=code))
    kb.adjust(3)
    await safe_edit(call, _("settings.btn.lang"), kb.as_markup())
    await safe_answer(call)


@router.callback_query(SetCb.filter(F.action.in_({"voice", "urgent"})))
async def cb_toggle(
    call: CallbackQuery, callback_data: SetCb, session: AsyncSession, user: User, _: Translator
) -> None:
    field = "voice_enabled" if callback_data.action == "voice" else "quiet_allow_urgent"
    await user_service.update_settings(session, user, **{field: not getattr(user, field)})
    text, markup = panel(user, _)
    await safe_edit(call, text, markup)
    await safe_answer(call, _("settings.saved"))


@router.callback_query(SetCb.filter(F.action == "call"))
async def cb_call(call: CallbackQuery, session: AsyncSession, user: User, settings: Settings, _: Translator) -> None:
    if not settings.calls_enabled and not user.call_enabled:
        await safe_answer(call, _("settings.call_unavailable"), alert=True)
        return
    await user_service.update_settings(session, user, call_enabled=not user.call_enabled)
    text, markup = panel(user, _)
    await safe_edit(call, text, markup)
    await safe_answer(call, _("settings.saved"))
    if user.call_enabled:
        account = f"@{settings.userbot_username}" if settings.userbot_username else settings.userbot_phone or "—"
        await call.message.answer(_("settings.call_hint", account=account))


@router.callback_query(SetCb.filter(F.action == "tz"))
async def cb_tz(
    call: CallbackQuery, callback_data: SetCb, state: FSMContext, session: AsyncSession, user: User, _: Translator
) -> None:
    if callback_data.value and timeutil.is_valid_tz(callback_data.value):
        await state.clear()
        await user_service.update_settings(session, user, timezone=callback_data.value)
        text, markup = panel(user, _)
        await safe_edit(call, text, markup)
        await safe_answer(call, _("settings.saved"))
        return
    kb = InlineKeyboardBuilder()
    for name in TZ_PRESETS:
        kb.button(text=name, callback_data=SetCb(action="tz", value=name))
    kb.adjust(2)
    await state.set_state(SettingsInput.timezone)
    await safe_edit(call, _("settings.ask_tz"), kb.as_markup())
    await safe_answer(call)


@router.callback_query(SetCb.filter(F.action.in_({"quiet", "digest"})))
async def cb_ask_time(call: CallbackQuery, callback_data: SetCb, state: FSMContext, _: Translator) -> None:
    if callback_data.action == "quiet":
        await state.set_state(SettingsInput.quiet)
        await call.message.answer(_("settings.ask_quiet"))
    else:
        await state.set_state(SettingsInput.digest)
        await call.message.answer(_("settings.ask_digest"))
    await safe_answer(call)


async def _saved(message: Message, state: FSMContext, user: User, _: Translator) -> None:
    await state.clear()
    text, markup = panel(user, _)
    await message.answer(_("settings.saved") + "\n\n" + text, reply_markup=markup)


@router.message(SettingsInput.timezone, F.text)
async def on_tz(message: Message, state: FSMContext, session: AsyncSession, user: User, _: Translator) -> None:
    value = message.text.strip()
    if not timeutil.is_valid_tz(value):
        await message.answer(_("settings.bad_tz"))
        return
    await user_service.update_settings(session, user, timezone=value)
    await _saved(message, state, user, _)


@router.message(SettingsInput.quiet, F.text)
async def on_quiet(message: Message, state: FSMContext, session: AsyncSession, user: User, _: Translator) -> None:
    value = message.text.strip().replace(" ", "")
    if value == "-":
        await user_service.update_settings(session, user, quiet_start=None, quiet_end=None)
        await _saved(message, state, user, _)
        return
    parts = value.replace("–", "-").split("-")
    times = [timeutil.parse_hhmm(p) for p in parts] if len(parts) == 2 else []
    if len(times) != 2 or None in times:
        await message.answer(_("settings.bad_quiet"))
        return
    start, end = (t.strftime("%H:%M") for t in times)
    await user_service.update_settings(session, user, quiet_start=start, quiet_end=end)
    await _saved(message, state, user, _)


@router.message(SettingsInput.digest, F.text)
async def on_digest(message: Message, state: FSMContext, session: AsyncSession, user: User, _: Translator) -> None:
    value = message.text.strip()
    if value == "-":
        await user_service.update_settings(session, user, digest_time=None)
        await _saved(message, state, user, _)
        return
    parsed = timeutil.parse_hhmm(value)
    if parsed is None:
        await message.answer(_("settings.bad_time"))
        return
    await user_service.update_settings(session, user, digest_time=parsed.strftime("%H:%M"))
    await _saved(message, state, user, _)
