import contextlib
from html import escape

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.render import service_error, space_title
from app.db.models import Space, User
from app.i18n import Translator
from app.services import spaces as space_service
from app.services.errors import ServiceError

router = Router(name="common")
router.message.filter(F.chat.type == "private")


@router.message(CommandStart(deep_link=True))
async def cmd_start_link(
    message: Message,
    command: CommandObject,
    bot: Bot,
    session: AsyncSession,
    user: User,
    is_new_user: bool,
    _: Translator,
) -> None:
    args = command.args or ""
    if not args.startswith("inv_"):
        await cmd_start(message, user, await space_service.active_space(session, user), is_new_user, _)
        return
    if is_new_user:
        await message.answer(_("start.new", name=escape(user.full_name or "")))
    try:
        space = await space_service.accept_invite(session, user, args[4:])
    except ServiceError as exc:
        await message.answer(service_error(exc, _))
        return
    await message.answer(_("invite.joined", name=escape(space.name)))
    owner = await session.get(User, space.owner_id)
    if owner and owner.id != user.id:
        owner_t = Translator(owner.language)
        with contextlib.suppress(TelegramAPIError):
            await bot.send_message(
                owner.telegram_id,
                owner_t("invite.new_member", name=escape(user.display_name), space=escape(space.name)),
            )


@router.message(CommandStart())
async def cmd_start(message: Message, user: User, space: Space, is_new_user: bool, _: Translator) -> None:
    if is_new_user:
        await message.answer(_("start.new", name=escape(user.full_name or user.username or "")))
    else:
        await message.answer(
            _("start.back", name=escape(user.full_name or ""), space=escape(space_title(space, _)))
        )


@router.message(Command("help"))
async def cmd_help(message: Message, _: Translator) -> None:
    await message.answer(_("help"))
