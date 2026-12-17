import math
from datetime import timedelta
from html import escape

from aiogram import F, Router
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import keyboards as kb
from app.bot.render import service_error, space_title, task_card, task_line
from app.bot.states import EditTask, NewTask, ReminderInput
from app.bot.utils import preset_time, safe_answer, safe_edit
from app.db.models import Priority, User
from app.i18n import Translator
from app.services import spaces as space_service
from app.services import tasks as task_service
from app.services import timeutil
from app.services.errors import ServiceError
from app.services.permissions import Ctx, Perm

router = Router(name="tasks")
router.message.filter(F.chat.type == "private")
PAGE = 6


@router.message(Command("cancel"), StateFilter("*"))
async def cmd_cancel(message: Message, state: FSMContext, _: Translator) -> None:
    await state.clear()
    await message.answer(_("new.cancelled"))


async def show_card(
    target: Message | CallbackQuery, session: AsyncSession, ctx: Ctx, task_id: int, _: Translator
) -> None:
    try:
        task = await task_service.get_task(session, ctx, task_id)
        reminders = await task_service.task_reminders(session, ctx, task_id)
    except ServiceError as exc:
        if isinstance(target, CallbackQuery):
            await safe_answer(target, service_error(exc, _), alert=True)
        else:
            await target.answer(service_error(exc, _))
        return
    text = task_card(task, ctx.user, _, reminders)
    markup = kb.task_kb(task, _)
    if isinstance(target, CallbackQuery):
        await safe_edit(target, text, markup)
        await safe_answer(target)
    else:
        await target.answer(text, reply_markup=markup)


@router.message(Command("new"))
async def cmd_new(message: Message, state: FSMContext, ctx: Ctx, _: Translator) -> None:
    if not ctx.can(Perm.create_task):
        await message.answer(_("err.forbidden"))
        return
    await state.clear()
    await state.set_state(NewTask.title)
    await message.answer(_("new.title"))


@router.message(NewTask.title, F.text)
async def new_title(message: Message, state: FSMContext, _: Translator) -> None:
    await state.update_data(title=message.text.strip()[:255])
    await state.set_state(NewTask.description)
    await message.answer(_("new.description"), reply_markup=kb.new_step_kb("desc", [("skip", _("btn.skip"))]))


async def _ask_due(message: Message, state: FSMContext, _: Translator) -> None:
    await state.set_state(NewTask.due)
    await message.answer(_("new.due"), reply_markup=kb.due_kb(_))


@router.message(NewTask.description, F.text)
async def new_description(message: Message, state: FSMContext, _: Translator) -> None:
    await state.update_data(description=message.text.strip())
    await _ask_due(message, state, _)


@router.callback_query(NewTask.description, kb.NewCb.filter(F.step == "desc"))
async def new_description_skip(call: CallbackQuery, state: FSMContext, _: Translator) -> None:
    await safe_answer(call)
    await _ask_due(call.message, state, _)


async def _ask_priority(message: Message, state: FSMContext, _: Translator) -> None:
    await state.set_state(NewTask.priority)
    options = [(p.value, _(f"prio.{p.value}")) for p in Priority]
    await message.answer(_("new.priority"), reply_markup=kb.new_step_kb("prio", options))


@router.callback_query(NewTask.due, kb.DueCb.filter())
async def new_due_preset(
    call: CallbackQuery, callback_data: kb.DueCb, state: FSMContext, user: User, _: Translator
) -> None:
    due = None if callback_data.preset == "none" else preset_time(callback_data.preset, user)
    await state.update_data(due=due.isoformat() if due else None)
    await safe_answer(call)
    await _ask_priority(call.message, state, _)


@router.message(NewTask.due, F.text)
async def new_due_text(message: Message, state: FSMContext, user: User, _: Translator) -> None:
    due = timeutil.parse_local(message.text, user.timezone)
    if due is None:
        await message.answer(_("new.due_bad"), reply_markup=kb.due_kb(_))
        return
    await state.update_data(due=due.isoformat())
    await _ask_priority(message, state, _)


@router.callback_query(NewTask.priority, kb.NewCb.filter(F.step == "prio"))
async def new_priority(
    call: CallbackQuery,
    callback_data: kb.NewCb,
    state: FSMContext,
    session: AsyncSession,
    ctx: Ctx,
    _: Translator,
) -> None:
    await state.update_data(priority=callback_data.value)
    await safe_answer(call)
    if ctx.is_team and ctx.can(Perm.assign_others):
        members = await space_service.list_members(session, ctx.space.id)
        options = [
            (str(m.user_id), _("btn.me") if m.user_id == ctx.user.id else m.user.display_name[:30])
            for m in members
        ]
        if len(options) > 1:
            await state.set_state(NewTask.assignee)
            await call.message.answer(_("new.assignee"), reply_markup=kb.new_step_kb("who", options))
            return
    await _finish_new(call.message, state, session, ctx, _, None)


@router.callback_query(NewTask.assignee, kb.NewCb.filter(F.step == "who"))
async def new_assignee(
    call: CallbackQuery,
    callback_data: kb.NewCb,
    state: FSMContext,
    session: AsyncSession,
    ctx: Ctx,
    _: Translator,
) -> None:
    await safe_answer(call)
    await _finish_new(call.message, state, session, ctx, _, int(callback_data.value))


async def _finish_new(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    ctx: Ctx,
    _: Translator,
    assignee_id: int | None,
) -> None:
    data = await state.get_data()
    await state.clear()
    due = timeutil.parse_iso_any(data["due"], ctx.user.timezone) if data.get("due") else None
    try:
        task = await task_service.create_task(
            session,
            ctx,
            title=data["title"],
            description=data.get("description"),
            due_at=due,
            priority=Priority(data.get("priority", "medium")),
            assignee_id=assignee_id,
        )
    except ServiceError as exc:
        await message.answer(service_error(exc, _))
        return
    await message.answer(
        _("new.created") + "\n\n" + task_card(task, ctx.user, _), reply_markup=kb.task_kb(task, _)
    )


async def render_list(session: AsyncSession, ctx: Ctx, view: str, page: int, _: Translator):
    f = task_service.TaskFilter(view=view)
    tasks, total = await task_service.list_tasks(session, ctx, f, limit=PAGE, offset=page * PAGE)
    pages = max(1, math.ceil(total / PAGE))
    header = f"{_(f'tasks.title.{view}')} · {escape(space_title(ctx.space, _))} ({total})"
    body = "\n".join(task_line(t, ctx.user) for t in tasks) if tasks else _("tasks.empty")
    return f"{header}\n\n{body}", kb.list_kb(tasks, view, page, pages, _)


@router.message(Command("tasks"))
async def cmd_tasks(message: Message, session: AsyncSession, ctx: Ctx, _: Translator) -> None:
    text, markup = await render_list(session, ctx, "today", 0, _)
    await message.answer(text, reply_markup=markup)


@router.callback_query(kb.ListCb.filter())
async def cb_list(
    call: CallbackQuery, callback_data: kb.ListCb, session: AsyncSession, ctx: Ctx, _: Translator
) -> None:
    view = callback_data.view if callback_data.view in kb.VIEWS else "open"
    text, markup = await render_list(session, ctx, view, max(0, callback_data.page), _)
    await safe_edit(call, text, markup)
    await safe_answer(call)


@router.callback_query(kb.TaskCb.filter(F.action == "view"))
async def cb_view(
    call: CallbackQuery,
    callback_data: kb.TaskCb,
    state: FSMContext,
    session: AsyncSession,
    ctx: Ctx,
    _: Translator,
) -> None:
    await state.clear()
    await show_card(call, session, ctx, callback_data.id, _)


@router.callback_query(kb.TaskCb.filter(F.action == "done"))
async def cb_done(
    call: CallbackQuery, callback_data: kb.TaskCb, session: AsyncSession, ctx: Ctx, _: Translator
) -> None:
    try:
        task, nxt = await task_service.complete_task(session, ctx, callback_data.id)
    except ServiceError as exc:
        await safe_answer(call, service_error(exc, _), alert=True)
        return
    await safe_edit(call, task_card(task, ctx.user, _), kb.task_kb(task, _))
    await safe_answer(call, _("task.completed", title=task.title))
    if nxt:
        await call.message.answer(
            _("task.next_created", due=timeutil.fmt(nxt.due_at, ctx.user.timezone))
            + "\n\n"
            + task_card(nxt, ctx.user, _),
            reply_markup=kb.task_kb(nxt, _),
        )


@router.callback_query(kb.TaskCb.filter(F.action == "del"))
async def cb_delete(
    call: CallbackQuery, callback_data: kb.TaskCb, session: AsyncSession, ctx: Ctx, _: Translator
) -> None:
    try:
        task = await task_service.get_task(session, ctx, callback_data.id)
    except ServiceError as exc:
        await safe_answer(call, service_error(exc, _), alert=True)
        return
    if not ctx.can_delete_task(task):
        await safe_answer(call, _("err.cannot_delete"), alert=True)
        return
    await safe_edit(call, _("task.delete_confirm", title=task.title), kb.confirm_delete_kb(task.id, _))
    await safe_answer(call)


@router.callback_query(kb.TaskCb.filter(F.action == "del_yes"))
async def cb_delete_yes(
    call: CallbackQuery, callback_data: kb.TaskCb, session: AsyncSession, ctx: Ctx, _: Translator
) -> None:
    try:
        title = await task_service.delete_task(session, ctx, callback_data.id)
    except ServiceError as exc:
        await safe_answer(call, service_error(exc, _), alert=True)
        return
    await safe_edit(call, _("task.deleted", title=title))
    await safe_answer(call)


@router.callback_query(kb.TaskCb.filter(F.action == "edit"))
async def cb_edit(
    call: CallbackQuery, callback_data: kb.TaskCb, session: AsyncSession, ctx: Ctx, _: Translator
) -> None:
    try:
        task = await task_service.get_task(session, ctx, callback_data.id)
    except ServiceError as exc:
        await safe_answer(call, service_error(exc, _), alert=True)
        return
    if not ctx.can_edit_task(task):
        await safe_answer(call, _("err.cannot_edit"), alert=True)
        return
    await safe_edit(call, _("edit.choose"), kb.edit_fields_kb(task.id, _))
    await safe_answer(call)


@router.callback_query(kb.EditCb.filter())
async def cb_edit_field(
    call: CallbackQuery, callback_data: kb.EditCb, state: FSMContext, _: Translator
) -> None:
    await safe_answer(call)
    await state.update_data(task_id=callback_data.id, field=callback_data.field)
    if callback_data.field == "priority":
        await safe_edit(call, _("new.priority"), kb.priority_kb(callback_data.id, _))
    elif callback_data.field == "due":
        await state.set_state(EditTask.due)
        await call.message.answer(_("new.due"), reply_markup=kb.due_kb(_))
    else:
        await state.set_state(EditTask.value)
        await call.message.answer(_(f"edit.ask.{callback_data.field}"))


async def _save_edit(
    message: Message, state: FSMContext, session: AsyncSession, ctx: Ctx, _: Translator, **fields
) -> None:
    data = await state.get_data()
    await state.clear()
    try:
        task = await task_service.update_task(session, ctx, data["task_id"], **fields)
    except ServiceError as exc:
        await message.answer(service_error(exc, _))
        return
    await message.answer(
        _("edit.saved") + "\n\n" + task_card(task, ctx.user, _), reply_markup=kb.task_kb(task, _)
    )


@router.message(EditTask.value, F.text)
async def edit_value(
    message: Message, state: FSMContext, session: AsyncSession, ctx: Ctx, _: Translator
) -> None:
    field = (await state.get_data()).get("field")
    if field not in ("title", "description"):
        await state.clear()
        return
    await _save_edit(message, state, session, ctx, _, **{field: message.text})


@router.callback_query(EditTask.due, kb.DueCb.filter())
async def edit_due_preset(
    call: CallbackQuery,
    callback_data: kb.DueCb,
    state: FSMContext,
    session: AsyncSession,
    ctx: Ctx,
    _: Translator,
) -> None:
    await safe_answer(call)
    due = None if callback_data.preset == "none" else preset_time(callback_data.preset, ctx.user)
    await _save_edit(call.message, state, session, ctx, _, due_at=due)


@router.message(EditTask.due, F.text)
async def edit_due_text(
    message: Message, state: FSMContext, session: AsyncSession, ctx: Ctx, _: Translator
) -> None:
    due = timeutil.parse_local(message.text, ctx.user.timezone)
    if due is None:
        await message.answer(_("new.due_bad"))
        return
    await _save_edit(message, state, session, ctx, _, due_at=due)


@router.callback_query(kb.PrioCb.filter())
async def cb_priority(
    call: CallbackQuery, callback_data: kb.PrioCb, session: AsyncSession, ctx: Ctx, _: Translator
) -> None:
    try:
        await task_service.update_task(session, ctx, callback_data.id, priority=callback_data.value)
    except ServiceError as exc:
        await safe_answer(call, service_error(exc, _), alert=True)
        return
    await show_card(call, session, ctx, callback_data.id, _)


@router.callback_query(kb.TaskCb.filter(F.action == "assign"))
async def cb_assign(
    call: CallbackQuery, callback_data: kb.TaskCb, session: AsyncSession, ctx: Ctx, _: Translator
) -> None:
    members = await space_service.list_members(session, ctx.space.id)
    await safe_edit(call, _("assign.choose"), kb.assign_kb(callback_data.id, members, _))
    await safe_answer(call)


@router.callback_query(kb.AssignCb.filter())
async def cb_assign_pick(
    call: CallbackQuery, callback_data: kb.AssignCb, session: AsyncSession, ctx: Ctx, _: Translator
) -> None:
    try:
        await task_service.assign_task(session, ctx, callback_data.id, callback_data.user)
    except ServiceError as exc:
        await safe_answer(call, service_error(exc, _), alert=True)
        return
    await show_card(call, session, ctx, callback_data.id, _)


@router.callback_query(kb.TaskCb.filter(F.action == "remind"))
async def cb_remind(
    call: CallbackQuery, callback_data: kb.TaskCb, session: AsyncSession, ctx: Ctx, _: Translator
) -> None:
    try:
        task = await task_service.get_task(session, ctx, callback_data.id)
    except ServiceError as exc:
        await safe_answer(call, service_error(exc, _), alert=True)
        return
    await safe_edit(call, _("remind.choose"), kb.remind_kb(task, _))
    await safe_answer(call)


OFFSETS = {
    "at_due": timedelta(0),
    "m10": timedelta(minutes=10),
    "h1": timedelta(hours=1),
    "d1": timedelta(days=1),
}


@router.callback_query(kb.RemindCb.filter())
async def cb_remind_preset(
    call: CallbackQuery,
    callback_data: kb.RemindCb,
    state: FSMContext,
    session: AsyncSession,
    ctx: Ctx,
    _: Translator,
) -> None:
    if callback_data.preset == "custom":
        await state.set_state(ReminderInput.when)
        await state.update_data(task_id=callback_data.id)
        await safe_answer(call)
        await call.message.answer(_("remind.ask_time"))
        return
    try:
        task = await task_service.get_task(session, ctx, callback_data.id)
        if callback_data.preset in OFFSETS and task.due_at:
            at = task.due_at - OFFSETS[callback_data.preset]
        else:
            at = preset_time(callback_data.preset, ctx.user)
        await task_service.add_reminder(session, ctx, task.id, at)
    except ServiceError as exc:
        await safe_answer(call, service_error(exc, _), alert=True)
        return
    await safe_answer(call, _("remind.added", at=timeutil.fmt(at, ctx.user.timezone)))
    await show_card(call, session, ctx, callback_data.id, _)


@router.message(ReminderInput.when, F.text)
async def remind_custom(
    message: Message, state: FSMContext, session: AsyncSession, ctx: Ctx, _: Translator
) -> None:
    at = timeutil.parse_local(message.text, ctx.user.timezone)
    if at is None:
        await message.answer(_("new.due_bad"))
        return
    task_id = (await state.get_data())["task_id"]
    await state.clear()
    try:
        await task_service.add_reminder(session, ctx, task_id, at)
    except ServiceError as exc:
        await message.answer(service_error(exc, _))
        return
    await message.answer(_("remind.added", at=timeutil.fmt(at, ctx.user.timezone)))
    await show_card(message, session, ctx, task_id, _)
