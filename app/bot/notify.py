import logging
from html import escape

from aiogram import Bot
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import keyboards as kb
from app.bot.render import task_card
from app.db.models import Space, SpaceType, Task, User
from app.i18n import Translator
from app.services.events import Event

log = logging.getLogger(__name__)


async def dispatch(bot: Bot, session: AsyncSession, events: list[Event]) -> None:
    for event in events:
        try:
            await _handle(bot, session, event)
        except Exception:
            log.exception("notification failed: %s", event.kind)


async def _send_card(bot: Bot, recipient: User, header: str, task: Task) -> None:
    _ = Translator(recipient.language)
    await bot.send_message(
        recipient.telegram_id,
        header + "\n\n" + task_card(task, recipient, _),
        reply_markup=kb.task_kb(task, _),
    )


async def _handle(bot: Bot, session: AsyncSession, event: Event) -> None:
    actor = await session.get(User, event.actor_id)
    space = await session.get(Space, event.space_id)
    task = await session.get(Task, event.task_id) if event.task_id else None
    if actor is None or space is None:
        return
    name = escape(actor.display_name)

    if task and event.kind in ("task_created", "task_assigned"):
        if task.assignee and task.assignee_id != actor.id:
            _ = Translator(task.assignee.language)
            await _send_card(bot, task.assignee, _("notify.assigned", actor=name), task)
    if task and event.kind == "task_completed" and space.type == SpaceType.team:
        if task.creator_id != actor.id:
            _ = Translator(task.creator.language)
            await _send_card(bot, task.creator, _("notify.completed", actor=name), task)

    if space.linked_group_chat_id and task:
        _ = Translator(actor.language)
        if event.kind == "task_created":
            await bot.send_message(
                space.linked_group_chat_id,
                _("group.created", actor=name) + "\n\n" + task_card(task, actor, _),
            )
        elif event.kind == "task_completed":
            await bot.send_message(
                space.linked_group_chat_id, _("group.completed", actor=name, title=escape(task.title))
            )
