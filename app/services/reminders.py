from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    Channel,
    Priority,
    Reminder,
    ReminderStatus,
    Space,
    SpaceMember,
    SpaceType,
    Task,
    TaskStatus,
    User,
)
from app.services import timeutil

OPEN = (TaskStatus.todo, TaskStatus.in_progress)
STUCK_AFTER = timedelta(minutes=10)
MAX_ATTEMPTS = 3
DIGEST_WINDOW = timedelta(hours=3)


@dataclass(slots=True)
class Delivery:
    channel: Channel
    silent: bool = False


def choose_channel(
    reminder: Reminder,
    user: User,
    task: Task,
    now: datetime,
    *,
    calls_available: bool,
    tts_available: bool,
) -> Delivery:
    wanted = reminder.channel
    if wanted == Channel.message and task.priority == Priority.urgent:
        wanted = Channel.call
    elif wanted == Channel.message and task.priority == Priority.high and user.voice_enabled:
        wanted = Channel.voice

    can_call = calls_available and user.call_enabled
    can_voice = tts_available and user.voice_enabled
    if wanted == Channel.call and not can_call:
        wanted = Channel.voice if can_voice else Channel.message
    if wanted == Channel.voice and not can_voice:
        wanted = Channel.message

    quiet = timeutil.in_quiet_hours(now, user.timezone, user.quiet_start, user.quiet_end)
    if quiet:
        bypass = task.priority == Priority.urgent and user.quiet_allow_urgent
        if not bypass:
            return Delivery(Channel.message, silent=True)
    return Delivery(wanted)


async def claim_due(session: AsyncSession, now: datetime, limit: int = 50) -> list[Reminder]:
    await session.execute(
        update(Reminder)
        .where(
            Reminder.status == ReminderStatus.processing,
            Reminder.remind_at < now - STUCK_AFTER,
            Reminder.attempts < MAX_ATTEMPTS,
        )
        .values(status=ReminderStatus.pending)
    )
    rows = await session.scalars(
        select(Reminder.id)
        .where(Reminder.status == ReminderStatus.pending, Reminder.remind_at <= now)
        .order_by(Reminder.remind_at)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    ids = list(rows)
    if not ids:
        return []
    await session.execute(
        update(Reminder)
        .where(Reminder.id.in_(ids), Reminder.status == ReminderStatus.pending)
        .values(status=ReminderStatus.processing, attempts=Reminder.attempts + 1)
    )
    await session.commit()
    result = await session.scalars(select(Reminder).where(Reminder.id.in_(ids)))
    return list(result.unique())


async def mark(session: AsyncSession, reminder_id: int, status: ReminderStatus, error: str | None = None) -> None:
    await session.execute(
        update(Reminder)
        .where(Reminder.id == reminder_id)
        .values(status=status, last_error=(error or None) and error[:255])
    )


async def snooze(session: AsyncSession, reminder_id: int, user: User, minutes: int) -> Reminder | None:
    original = await session.get(Reminder, reminder_id)
    if original is None or original.user_id != user.id or not original.task.is_open:
        return None
    if original.status in (ReminderStatus.sent, ReminderStatus.failed, ReminderStatus.processing):
        original.status = ReminderStatus.snoozed
    new = Reminder(
        task_id=original.task_id,
        user_id=user.id,
        remind_at=timeutil.now_utc() + timedelta(minutes=minutes),
        channel=Channel.message if original.channel == Channel.call else original.channel,
    )
    session.add(new)
    await session.flush()
    return new


async def overdue_tasks(session: AsyncSession, now: datetime, limit: int = 100) -> list[Task]:
    rows = await session.scalars(
        select(Task)
        .where(
            Task.status.in_(OPEN),
            Task.due_at.is_not(None),
            Task.due_at < now,
            Task.overdue_notified.is_(False),
        )
        .limit(limit)
        .with_for_update(skip_locked=True, of=Task)
    )
    return list(rows.unique())


async def users_for_digest(session: AsyncSession, now: datetime) -> list[User]:
    rows = await session.scalars(select(User).where(User.digest_time.is_not(None)))
    result = []
    for user in rows:
        local = timeutil.to_local(now, user.timezone)
        at = timeutil.parse_hhmm(user.digest_time or "")
        if at is None or user.last_digest_on == local.date():
            continue
        target = datetime.combine(local.date(), at, tzinfo=local.tzinfo)
        if local < target:
            continue
        if local - target > DIGEST_WINDOW:
            user.last_digest_on = local.date()
            continue
        result.append(user)
    return result


@dataclass(slots=True)
class DigestItem:
    task: Task
    space: Space
    overdue: bool


async def digest_for(session: AsyncSession, user: User, now: datetime) -> list[DigestItem]:
    today = timeutil.to_local(now, user.timezone).date()
    _, end = timeutil.local_day_bounds(today, user.timezone)
    rows = await session.execute(
        select(Task, Space)
        .join(Space, Space.id == Task.space_id)
        .join(SpaceMember, (SpaceMember.space_id == Space.id) & (SpaceMember.user_id == user.id))
        .where(
            Task.status.in_(OPEN),
            Task.due_at.is_not(None),
            Task.due_at < end,
            or_(Task.assignee_id == user.id, (Task.assignee_id.is_(None)) & (Task.creator_id == user.id)),
        )
        .order_by(Task.due_at)
        .limit(30)
    )
    return [DigestItem(task, space, task.due_at < now) for task, space in rows.unique().all()]


def mark_digest_sent(user: User, today: date) -> None:
    user.last_digest_on = today


def overdue_recipients(task: Task, space: Space) -> list[User]:
    users = []
    if task.assignee:
        users.append(task.assignee)
    if space.type == SpaceType.team and task.creator and task.creator_id != task.assignee_id:
        users.append(task.creator)
    if not users and task.creator:
        users.append(task.creator)
    return users
