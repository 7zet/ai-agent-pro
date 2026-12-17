from aiogram import Router
from aiogram.types import CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import keyboards as kb
from app.bot.render import service_error, task_card
from app.bot.utils import safe_answer
from app.db.models import Reminder, User
from app.i18n import Translator
from app.services import permissions, timeutil
from app.services import reminders as rem_service
from app.services import tasks as task_service
from app.services.errors import ServiceError

router = Router(name="reminders")


@router.callback_query(kb.RemCb.filter())
async def on_reminder_action(
    call: CallbackQuery, callback_data: kb.RemCb, session: AsyncSession, user: User, _: Translator
) -> None:
    reminder = await session.get(Reminder, callback_data.id)
    if reminder is None or reminder.user_id != user.id or not reminder.task.is_open:
        await safe_answer(call, _("rem.gone"), alert=True)
        return
    if callback_data.action == "snooze":
        minutes = min(max(callback_data.minutes, 1), 24 * 60)
        new = await rem_service.snooze(session, reminder.id, user, minutes)
        if new is None:
            await safe_answer(call, _("rem.gone"), alert=True)
            return
        await safe_answer(call, _("rem.snoozed", at=timeutil.fmt(new.remind_at, user.timezone)))
        await call.message.edit_reply_markup(reply_markup=None)
        return
    try:
        ctx = await permissions.context(session, user, reminder.task.space_id)
        task, nxt = await task_service.complete_task(session, ctx, reminder.task_id)
    except ServiceError as exc:
        await safe_answer(call, service_error(exc, _), alert=True)
        return
    await safe_answer(call, _("task.completed", title=task.title))
    await call.message.edit_reply_markup(reply_markup=None)
    if nxt:
        await call.message.answer(
            _("task.next_created", due=timeutil.fmt(nxt.due_at, user.timezone)) + "\n\n" + task_card(nxt, user, _),
            reply_markup=kb.task_kb(nxt, _),
        )
