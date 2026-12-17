from aiogram import Router
from aiogram.filters import Command, CommandStart
from aiogram.types import Message

from app.db.models import Space, User
from app.i18n import Translator

router = Router(name="common")


@router.message(CommandStart())
async def cmd_start(message: Message, user: User, space: Space, is_new_user: bool, _: Translator) -> None:
    if is_new_user:
        await message.answer(_("start.new", name=user.full_name or user.username or ""))
    else:
        await message.answer(_("start.back", name=user.full_name or "", space=space.name))


@router.message(Command("help"))
async def cmd_help(message: Message, _: Translator) -> None:
    await message.answer(_("help"))
