from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    ActivityLog,
    Channel,
    Priority,
    Reminder,
    ReminderStatus,
    Task,
    TaskComment,
    TaskStatus,
)
from app.services import timeutil
from app.services.errors import Forbidden, Invalid, NotFound
from app.services.events import Event, emit
from app.services.permissions import Ctx, Perm
from app.services.spaces import get_membership

OPEN = (TaskStatus.todo, TaskStatus.in_progress)
EDITABLE = {"title", "description", "due_at", "priority", "status", "recurrence", "tags"}


@dataclass(slots=True)
class TaskFilter:
    view: str = "open"
    status: TaskStatus | None = None
    assignee_id: int | None = None
    priority: Priority | None = None
    due_from: datetime | None = None
    due_to: datetime | None = None
    search: str | None = None


async def log(session: AsyncSession, ctx: Ctx, action: str, task: Task | None = None, **payload) -> None:
    session.add(
        ActivityLog(
            space_id=ctx.space.id,
            user_id=ctx.user.id,
            task_id=task.id if task else None,
            action=action,
            payload=payload,
        )
    )


async def _check_assignee(session: AsyncSession, ctx: Ctx, assignee_id: int | None) -> None:
    if assignee_id is None or assignee_id == ctx.user.id:
        return
    ctx.require(Perm.assign_others)
    if await get_membership(session, ctx.space.id, assignee_id) is None:
        raise Invalid("assignee_not_member")


def _clean_title(title: str) -> str:
    title = (title or "").strip()
    if not title:
        raise Invalid("empty_title")
    return title[:255]


async def create_task(
    session: AsyncSession,
    ctx: Ctx,
    title: str,
    description: str | None = None,
    assignee_id: int | None = None,
    due_at: datetime | None = None,
    priority: Priority = Priority.medium,
    recurrence: str | None = None,
    tags: list[str] | None = None,
) -> Task:
    ctx.require(Perm.create_task)
    if assignee_id is None:
        assignee_id = ctx.user.id
    await _check_assignee(session, ctx, assignee_id)
    if recurrence:
        if due_at is None:
            raise Invalid("recurrence_needs_due")
        try:
            recurrence = timeutil.validate_rrule(recurrence)
        except (ValueError, TypeError) as exc:
            raise Invalid("bad_rrule") from exc
        due_at = timeutil.first_occurrence(recurrence, due_at, ctx.user.timezone)

    task = Task(
        space_id=ctx.space.id,
        title=_clean_title(title),
        description=(description or "").strip() or None,
        creator_id=ctx.user.id,
        assignee_id=assignee_id,
        due_at=due_at,
        priority=Priority(priority),
        recurrence=recurrence,
        tags=tags or [],
    )
    session.add(task)
    await session.flush()
    await session.refresh(task, ["creator", "assignee"])
    await log(session, ctx, "task_created", task, title=task.title)
    emit(session, Event("task_created", ctx.space.id, ctx.user.id, task.id))
    return task


async def get_task(session: AsyncSession, ctx: Ctx, task_id: int) -> Task:
    task = await session.scalar(select(Task).where(Task.id == task_id, Task.space_id == ctx.space.id))
    if task is None:
        raise NotFound("task_not_found", task_id=task_id)
    return task


def _apply_filter(stmt, ctx: Ctx, f: TaskFilter):
    stmt = stmt.where(Task.space_id == ctx.space.id)
    now = timeutil.now_utc()
    if f.view == "today":
        today = timeutil.to_local(now, ctx.user.timezone).date()
        _, end = timeutil.local_day_bounds(today, ctx.user.timezone)
        stmt = stmt.where(Task.status.in_(OPEN), Task.due_at.is_not(None), Task.due_at < end)
    elif f.view == "overdue":
        stmt = stmt.where(Task.status.in_(OPEN), Task.due_at.is_not(None), Task.due_at < now)
    elif f.view == "open":
        stmt = stmt.where(Task.status.in_(OPEN))
    elif f.view == "done":
        stmt = stmt.where(Task.status == TaskStatus.done)
    if f.status:
        stmt = stmt.where(Task.status == f.status)
    if f.assignee_id:
        stmt = stmt.where(Task.assignee_id == f.assignee_id)
    if f.priority:
        stmt = stmt.where(Task.priority == f.priority)
    if f.due_from:
        stmt = stmt.where(Task.due_at >= f.due_from)
    if f.due_to:
        stmt = stmt.where(Task.due_at < f.due_to)
    if f.search:
        pattern = f"%{f.search.strip().lower()}%"
        stmt = stmt.where(or_(func.lower(Task.title).like(pattern), func.lower(Task.description).like(pattern)))
    return stmt


async def list_tasks(
    session: AsyncSession, ctx: Ctx, f: TaskFilter | None = None, limit: int = 10, offset: int = 0
) -> tuple[list[Task], int]:
    ctx.require(Perm.view)
    f = f or TaskFilter()
    total = await session.scalar(_apply_filter(select(func.count(Task.id)), ctx, f)) or 0
    stmt = _apply_filter(select(Task), ctx, f).order_by(Task.due_at.is_(None), Task.due_at, Task.id)
    rows = await session.scalars(stmt.limit(limit).offset(offset))
    return list(rows.unique()), total


async def update_task(session: AsyncSession, ctx: Ctx, task_id: int, **fields) -> Task:
    task = await get_task(session, ctx, task_id)
    if not ctx.can_edit_task(task):
        raise Forbidden("cannot_edit")
    changes = {}
    for key, value in fields.items():
        if key not in EDITABLE:
            continue
        if key == "title":
            value = _clean_title(value)
        elif key == "priority" and value is not None:
            value = Priority(value)
        elif key == "status" and value is not None:
            value = TaskStatus(value)
            if value == TaskStatus.done:
                await complete_task(session, ctx, task_id)
                continue
        elif key == "recurrence" and value:
            try:
                value = timeutil.validate_rrule(value)
            except (ValueError, TypeError) as exc:
                raise Invalid("bad_rrule") from exc
        old = getattr(task, key)
        if old == value:
            continue
        if key == "due_at":
            await _shift_reminders(session, task, old, value)
            task.overdue_notified = False
        setattr(task, key, value)
        changes[key] = str(value) if value is not None else None
    if changes:
        await session.flush()
        await log(session, ctx, "task_updated", task, **changes)
    return task


async def _shift_reminders(session: AsyncSession, task: Task, old: datetime | None, new: datetime | None) -> None:
    if old is None or new is None:
        return
    delta = new - old
    reminders = await session.scalars(
        select(Reminder).where(Reminder.task_id == task.id, Reminder.status == ReminderStatus.pending)
    )
    now = timeutil.now_utc()
    for r in reminders:
        r.remind_at = max(r.remind_at + delta, now)


async def cancel_reminders(session: AsyncSession, task_id: int) -> None:
    await session.execute(
        update(Reminder)
        .where(
            Reminder.task_id == task_id,
            Reminder.status.in_((ReminderStatus.pending, ReminderStatus.snoozed)),
        )
        .values(status=ReminderStatus.cancelled)
    )


async def complete_task(session: AsyncSession, ctx: Ctx, task_id: int) -> tuple[Task, Task | None]:
    task = await get_task(session, ctx, task_id)
    if not ctx.can_edit_task(task):
        raise Forbidden("cannot_edit")
    if task.status == TaskStatus.done:
        return task, None
    task.status = TaskStatus.done
    task.completed_at = timeutil.now_utc()
    await cancel_reminders(session, task.id)
    next_task = await _spawn_next(session, ctx, task)
    await session.flush()
    await log(session, ctx, "task_completed", task)
    emit(session, Event("task_completed", ctx.space.id, ctx.user.id, task.id))
    return task, next_task


async def _spawn_next(session: AsyncSession, ctx: Ctx, task: Task) -> Task | None:
    if not task.recurrence or task.due_at is None:
        return None
    tz_name = task.assignee.timezone if task.assignee else ctx.user.timezone
    nxt = timeutil.next_occurrence(task.recurrence, task.due_at, tz_name)
    now = timeutil.now_utc()
    while nxt is not None and nxt <= now:
        nxt = timeutil.next_occurrence(task.recurrence, nxt, tz_name)
    if nxt is None:
        return None
    clone = Task(
        space_id=task.space_id,
        title=task.title,
        description=task.description,
        priority=task.priority,
        creator_id=task.creator_id,
        assignee_id=task.assignee_id,
        due_at=nxt,
        recurrence=task.recurrence,
        tags=list(task.tags or []),
    )
    session.add(clone)
    await session.flush()
    olds = await session.scalars(select(Reminder).where(Reminder.task_id == task.id))
    for r in olds:
        offset: timedelta = task.due_at - r.remind_at
        session.add(Reminder(task_id=clone.id, user_id=r.user_id, remind_at=nxt - offset, channel=r.channel))
    await log(session, ctx, "task_recurred", clone, previous=task.id)
    return clone


async def delete_task(session: AsyncSession, ctx: Ctx, task_id: int) -> str:
    task = await get_task(session, ctx, task_id)
    if not ctx.can_delete_task(task):
        raise Forbidden("cannot_delete")
    title = task.title
    await log(session, ctx, "task_deleted", None, task_id=task.id, title=title)
    await session.execute(delete(Task).where(Task.id == task.id))
    await session.flush()
    return title


async def assign_task(session: AsyncSession, ctx: Ctx, task_id: int, assignee_id: int) -> Task:
    task = await get_task(session, ctx, task_id)
    if not ctx.can_edit_task(task):
        raise Forbidden("cannot_edit")
    await _check_assignee(session, ctx, assignee_id)
    if task.assignee_id == assignee_id:
        return task
    old_assignee = task.assignee_id
    task.assignee_id = assignee_id
    await session.execute(
        update(Reminder)
        .where(
            Reminder.task_id == task.id,
            Reminder.user_id == old_assignee,
            Reminder.status == ReminderStatus.pending,
        )
        .values(user_id=assignee_id)
    )
    await session.flush()
    await session.refresh(task, ["assignee"])
    await log(session, ctx, "task_assigned", task, assignee_id=assignee_id)
    emit(session, Event("task_assigned", ctx.space.id, ctx.user.id, task.id))
    return task


async def add_comment(session: AsyncSession, ctx: Ctx, task_id: int, text: str) -> TaskComment:
    ctx.require(Perm.create_task)
    task = await get_task(session, ctx, task_id)
    comment = TaskComment(task_id=task.id, user_id=ctx.user.id, text=text.strip()[:4000])
    session.add(comment)
    await session.flush()
    return comment


async def add_reminder(
    session: AsyncSession,
    ctx: Ctx,
    task_id: int,
    remind_at: datetime,
    channel: Channel = Channel.message,
    user_id: int | None = None,
) -> Reminder:
    task = await get_task(session, ctx, task_id)
    target = user_id or task.assignee_id or ctx.user.id
    if target != ctx.user.id and not ctx.can_edit_task(task):
        raise Forbidden("cannot_edit")
    if target == ctx.user.id and not ctx.can(Perm.view):
        raise Forbidden("cannot_edit")
    if remind_at <= timeutil.now_utc() - timedelta(minutes=1):
        raise Invalid("reminder_in_past")
    reminder = Reminder(task_id=task.id, user_id=target, remind_at=remind_at, channel=Channel(channel))
    session.add(reminder)
    await session.flush()
    await log(session, ctx, "reminder_added", task, remind_at=remind_at.isoformat(), channel=channel)
    return reminder


async def task_reminders(session: AsyncSession, ctx: Ctx, task_id: int) -> list[Reminder]:
    task = await get_task(session, ctx, task_id)
    rows = await session.scalars(
        select(Reminder)
        .where(Reminder.task_id == task.id, Reminder.status == ReminderStatus.pending)
        .order_by(Reminder.remind_at)
    )
    return list(rows.unique())
