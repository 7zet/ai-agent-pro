import io
import logging
from html import escape

from aiogram import Bot, F, Router
from aiogram.enums import ChatAction
from aiogram.filters import StateFilter
from aiogram.filters.callback_data import CallbackData
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.orchestrator import Agent
from app.agent.pending import PendingStore
from app.agent.tools import execute_pending
from app.bot.render import agent_text, service_error
from app.bot.utils import safe_answer, safe_edit
from app.config import Settings
from app.db.models import User
from app.i18n import Translator
from app.integrations.stt import SpeechToText
from app.services.errors import ServiceError
from app.services.permissions import Ctx
from app.services.ratelimit import RateLimiter

log = logging.getLogger(__name__)
router = Router(name="agent")
router.message.filter(F.chat.type == "private", StateFilter(None))
MAX_VOICE_SECONDS = 120


class AgentCb(CallbackData, prefix="ag"):
    action: str
    id: str


async def _ask_agent(
    message: Message,
    text: str,
    session: AsyncSession,
    ctx: Ctx,
    agent: Agent | None,
    limiter: RateLimiter,
    settings: Settings,
    bot: Bot,
    _: Translator,
) -> None:
    if agent is None:
        await message.answer(_("agent.disabled"))
        return
    if not await limiter.hit(f"llm:{ctx.user.id}", settings.llm_rate_per_minute, 60):
        await message.answer(_("error.rate_limit"))
        return
    await bot.send_chat_action(message.chat.id, ChatAction.TYPING)
    reply = await agent.run(session, ctx, text)
    if reply.failed and not reply.text:
        await message.answer(_("agent.failed"))
    elif reply.text:
        await message.answer(agent_text(reply.text))
    for item in reply.confirmations:
        kb = InlineKeyboardBuilder()
        kb.button(text=_("btn.yes"), callback_data=AgentCb(action="ok", id=item.id))
        kb.button(text=_("btn.no"), callback_data=AgentCb(action="no", id=item.id))
        await message.answer(_("agent.confirm_prompt", summary=escape(item.summary)), reply_markup=kb.as_markup())


@router.message(F.text, ~F.text.startswith("/"))
async def on_text(
    message: Message,
    session: AsyncSession,
    ctx: Ctx,
    agent: Agent | None,
    limiter: RateLimiter,
    settings: Settings,
    bot: Bot,
    _: Translator,
) -> None:
    await _ask_agent(message, message.text, session, ctx, agent, limiter, settings, bot, _)


@router.message(F.voice | F.audio)
async def on_voice(
    message: Message,
    session: AsyncSession,
    ctx: Ctx,
    agent: Agent | None,
    stt: SpeechToText | None,
    limiter: RateLimiter,
    settings: Settings,
    bot: Bot,
    _: Translator,
) -> None:
    media = message.voice or message.audio
    if stt is None or agent is None:
        await message.answer(_("agent.voice_unavailable"))
        return
    if (media.duration or 0) > MAX_VOICE_SECONDS:
        await message.answer(_("agent.voice_too_long"))
        return
    if not await limiter.hit(f"stt:{ctx.user.id}", settings.llm_rate_per_minute, 60):
        await message.answer(_("error.rate_limit"))
        return
    await bot.send_chat_action(message.chat.id, ChatAction.TYPING)
    buffer = io.BytesIO()
    await bot.download(media, destination=buffer)
    try:
        text = await stt.transcribe(buffer.getvalue(), "voice.ogg")
    except Exception:
        log.exception("stt failed")
        text = ""
    if not text:
        await message.answer(_("agent.voice_failed"))
        return
    await message.answer(_("agent.heard", text=escape(text)))
    await _ask_agent(message, text, session, ctx, agent, limiter, settings, bot, _)


@router.callback_query(AgentCb.filter())
async def on_confirm(
    call: CallbackQuery, callback_data: AgentCb, session: AsyncSession, user: User, pending: PendingStore, _: Translator
) -> None:
    item = await pending.pop(callback_data.id, user.id)
    if item is None:
        await safe_answer(call, _("agent.expired"), alert=True)
        await safe_edit(call, _("agent.expired"))
        return
    if callback_data.action != "ok":
        await safe_edit(call, _("agent.cancelled"))
        await safe_answer(call)
        return
    try:
        result = await execute_pending(session, user, item)
    except ServiceError as exc:
        await safe_answer(call, service_error(exc, _), alert=True)
        return
    items = ", ".join(escape(str(x)) for values in result.values() for x in values)
    await safe_edit(call, _("agent.confirmed", items=items))
    await safe_answer(call)
