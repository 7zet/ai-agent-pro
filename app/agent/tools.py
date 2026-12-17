from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.pending import PendingAction, PendingStore
from app.db.models import Channel, Priority, Task, TaskStatus, User
from app.services import permissions, timeutil
from app.services import spaces as space_service
from app.services import tasks as task_service
from app.services.errors import Ambiguous, Invalid, ServiceError
from app.services.permissions import Ctx

MAX_LIST = 25

_PRIORITY = {"type": "string", "enum": [p.value for p in Priority]}
_STATUS = {"type": "string", "enum": [s.value for s in TaskStatus]}
_CHANNEL = {"type": "string", "enum": [c.value for c in Channel]}
_LOCAL_DT = {"type": "string", "description": "Local time in user's timezone, format YYYY-MM-DDTHH:MM"}


def _fn(name: str, description: str, properties: dict, required: list[str] | None = None) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required or [],
                "additionalProperties": False,
            },
        },
    }


REMINDER_ITEM = {
    "type": "object",
    "properties": {
        "remind_at": _LOCAL_DT,
        "offset_minutes": {"type": "integer", "description": "Minutes before due_at"},
        "channel": _CHANNEL,
    },
}

TOOLS = [
    _fn(
        "create_task",
        "Create a task in the active space.",
        {
            "title": {"type": "string"},
            "description": {"type": "string"},
            "assignee": {"type": "string", "description": "'me', a member name or @username"},
            "due_at": _LOCAL_DT,
            "priority": _PRIORITY,
            "recurrence": {"type": "string", "description": "iCal RRULE, e.g. FREQ=WEEKLY;BYDAY=MO"},
            "reminders": {"type": "array", "items": REMINDER_ITEM},
        },
        ["title"],
    ),
    _fn(
        "list_tasks",
        "List tasks in the active space.",
        {
            "view": {"type": "string", "enum": ["open", "today", "overdue", "done", "all"]},
            "status": _STATUS,
            "assignee": {"type": "string"},
            "priority": _PRIORITY,
            "due_from": _LOCAL_DT,
            "due_to": _LOCAL_DT,
            "search": {"type": "string"},
        },
    ),
    _fn(
        "update_task",
        "Change fields of one task.",
        {
            "task_id": {"type": "integer"},
            "title": {"type": "string"},
            "description": {"type": "string"},
            "due_at": _LOCAL_DT,
            "priority": _PRIORITY,
            "status": _STATUS,
            "recurrence": {"type": "string"},
        },
        ["task_id"],
    ),
    _fn("complete_task", "Mark a task as done.", {"task_id": {"type": "integer"}}, ["task_id"]),
    _fn(
        "delete_task",
        "Delete a task. The user will be asked to confirm with a button.",
        {"task_id": {"type": "integer"}},
        ["task_id"],
    ),
    _fn(
        "bulk_update",
        "Change several tasks at once (complete, cancel, reprioritize, move or delete). Needs user confirmation.",
        {
            "task_ids": {"type": "array", "items": {"type": "integer"}},
            "action": {"type": "string", "enum": ["complete", "cancel", "delete", "priority", "due_at"]},
            "priority": _PRIORITY,
            "due_at": _LOCAL_DT,
        },
        ["task_ids", "action"],
    ),
    _fn(
        "assign_task",
        "Assign a task to a space member.",
        {"task_id": {"type": "integer"}, "member": {"type": "string"}},
        ["task_id", "member"],
    ),
    _fn(
        "add_reminder",
        "Add a reminder for a task. Give either remind_at or offset_minutes (before due).",
        {
            "task_id": {"type": "integer"},
            "remind_at": _LOCAL_DT,
            "offset_minutes": {"type": "integer"},
            "channel": _CHANNEL,
        },
        ["task_id"],
    ),
    _fn("list_members", "List members of the active space.", {}),
    _fn("list_spaces", "List spaces the user belongs to.", {}),
    _fn("switch_space", "Switch the active space by name.", {"name": {"type": "string"}}, ["name"]),
    _fn(
        "summarize",
        "Stats for a report: created, completed, overdue and open tasks.",
        {"period": {"type": "string", "enum": ["today", "week"]}},
        ["period"],
    ),
]

CONFIRM_REQUIRED = {"delete_task", "bulk_update"}


class ToolExecutor:
    def __init__(self, session: AsyncSession, ctx: Ctx, pending: PendingStore) -> None:
        self.session = session
        self.ctx = ctx
        self.pending = pending
        self.confirmations: list[PendingAction] = []
        self.changed_space = False

    @property
    def tz(self) -> str:
        return self.ctx.user.timezone

    def _dt(self, value: str | None) -> datetime | None:
        if not value:
            return None
        try:
            return timeutil.parse_iso_any(value, self.tz)
        except ValueError as exc:
            raise Invalid("bad_datetime", value=value) from exc

    def _local(self, dt: datetime | None) -> str | None:
        return timeutil.to_local(dt, self.tz).strftime("%Y-%m-%d %H:%M") if dt else None

    def _task(self, task: Task) -> dict[str, Any]:
        return {
            "id": task.id,
            "title": task.title,
            "status": task.status.value,
            "priority": task.priority.value,
            "due": self._local(task.due_at),
            "assignee": task.assignee.display_name if task.assignee else None,
            "recurrence": task.recurrence,
            "overdue": bool(task.is_open and task.due_at and task.due_at < timeutil.now_utc()),
        }

    async def _member(self, query: str | None) -> User | None:
        if not query:
            return None
        if query.strip().lower() in ("me", "men", "o'zim", "ozim", "я", "мне", "себе", "myself"):
            return self.ctx.user
        return await space_service.resolve_member(self.session, self.ctx.space.id, query)

    async def run(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        handler = getattr(self, f"t_{name}", None)
        if handler is None:
            return {"error": "unknown_tool"}
        try:
            async with self.session.begin_nested():
                return await handler(**args)
        except Ambiguous as exc:
            return {
                "error": exc.code,
                "options": exc.params.get("options", []),
                "hint": "Ask the user which one they mean.",
            }
        except ServiceError as exc:
            return {"error": exc.code, **{k: v for k, v in exc.params.items() if isinstance(v, str | int)}}
        except (TypeError, ValueError) as exc:
            return {"error": "bad_arguments", "detail": str(exc)[:200]}

    async def t_create_task(
        self,
        title: str,
        description: str | None = None,
        assignee: str | None = None,
        due_at: str | None = None,
        priority: str | None = None,
        recurrence: str | None = None,
        reminders: list[dict] | None = None,
    ) -> dict:
        member = await self._member(assignee)
        due = self._dt(due_at)
        task = await task_service.create_task(
            self.session,
            self.ctx,
            title=title,
            description=description,
            assignee_id=member.id if member else None,
            due_at=due,
            priority=Priority(priority) if priority else Priority.medium,
            recurrence=recurrence,
        )
        added = []
        for item in reminders or []:
            at = self._reminder_time(task, item.get("remind_at"), item.get("offset_minutes"))
            r = await task_service.add_reminder(
                self.session, self.ctx, task.id, at, Channel(item.get("channel") or "message")
            )
            added.append(self._local(r.remind_at))
        return {"created": self._task(task), "reminders": added}

    def _reminder_time(self, task: Task, remind_at: str | None, offset: int | None) -> datetime:
        if remind_at:
            return self._dt(remind_at)
        if offset is not None and task.due_at:
            return task.due_at - timedelta(minutes=offset)
        if task.due_at:
            return task.due_at
        raise Invalid("reminder_needs_time")

    async def t_list_tasks(
        self,
        view: str = "open",
        status: str | None = None,
        assignee: str | None = None,
        priority: str | None = None,
        due_from: str | None = None,
        due_to: str | None = None,
        search: str | None = None,
    ) -> dict:
        member = await self._member(assignee)
        f = task_service.TaskFilter(
            view=view,
            status=TaskStatus(status) if status else None,
            assignee_id=member.id if member else None,
            priority=Priority(priority) if priority else None,
            due_from=self._dt(due_from),
            due_to=self._dt(due_to),
            search=search,
        )
        tasks, total = await task_service.list_tasks(self.session, self.ctx, f, limit=MAX_LIST)
        return {"total": total, "tasks": [self._task(t) for t in tasks]}

    async def t_update_task(self, task_id: int, **fields) -> dict:
        if "due_at" in fields:
            fields["due_at"] = self._dt(fields["due_at"])
        task = await task_service.update_task(self.session, self.ctx, task_id, **fields)
        return {"updated": self._task(task)}

    async def t_complete_task(self, task_id: int) -> dict:
        task, nxt = await task_service.complete_task(self.session, self.ctx, task_id)
        return {"completed": self._task(task), "next_occurrence": self._task(nxt) if nxt else None}

    async def t_delete_task(self, task_id: int) -> dict:
        task = await task_service.get_task(self.session, self.ctx, task_id)
        if not self.ctx.can_delete_task(task):
            return {"error": "cannot_delete"}
        item = await self.pending.put(
            self.ctx.user.id,
            self.ctx.space.id,
            "delete_task",
            {"task_id": task_id},
            f"🗑 #{task.id} {task.title}",
        )
        self.confirmations.append(item)
        return {
            "status": "awaiting_user_confirmation",
            "task": self._task(task),
            "hint": "Tell the user to confirm with the button below.",
        }

    async def t_bulk_update(
        self, task_ids: list[int], action: str, priority: str | None = None, due_at: str | None = None
    ) -> dict:
        ids = list(dict.fromkeys(task_ids))[:50]
        tasks = [await task_service.get_task(self.session, self.ctx, i) for i in ids]
        check = self.ctx.can_delete_task if action == "delete" else self.ctx.can_edit_task
        denied = [t.id for t in tasks if not check(t)]
        if denied:
            return {"error": "forbidden", "task_ids": denied}
        args: dict[str, Any] = {"task_ids": ids, "action": action}
        if action == "priority":
            args["priority"] = Priority(priority or "medium").value
        if action == "due_at":
            due = self._dt(due_at)
            if due is None:
                return {"error": "due_at_required"}
            args["due_at"] = due.isoformat()
        summary = f"{action}: " + ", ".join(f"#{t.id} {t.title[:30]}" for t in tasks)
        item = await self.pending.put(self.ctx.user.id, self.ctx.space.id, "bulk_update", args, summary)
        self.confirmations.append(item)
        return {"status": "awaiting_user_confirmation", "count": len(tasks)}

    async def t_assign_task(self, task_id: int, member: str) -> dict:
        user = await self._member(member)
        task = await task_service.assign_task(self.session, self.ctx, task_id, user.id)
        return {"assigned": self._task(task)}

    async def t_add_reminder(
        self,
        task_id: int,
        remind_at: str | None = None,
        offset_minutes: int | None = None,
        channel: str | None = None,
    ) -> dict:
        task = await task_service.get_task(self.session, self.ctx, task_id)
        at = self._reminder_time(task, remind_at, offset_minutes)
        r = await task_service.add_reminder(self.session, self.ctx, task.id, at, Channel(channel or "message"))
        return {"reminder": {"at": self._local(r.remind_at), "channel": r.channel.value, "task_id": task.id}}

    async def t_list_members(self) -> dict:
        members = await space_service.list_members(self.session, self.ctx.space.id)
        return {
            "space": self.ctx.space.name,
            "members": [
                {
                    "name": m.user.full_name,
                    "username": m.user.username,
                    "role": m.role.value,
                    "is_you": m.user_id == self.ctx.user.id,
                }
                for m in members
            ],
        }

    async def t_list_spaces(self) -> dict:
        rows = await space_service.user_spaces(self.session, self.ctx.user)
        return {
            "spaces": [
                {"name": s.name, "type": s.type.value, "role": r.value, "active": s.id == self.ctx.space.id}
                for s, r in rows
            ]
        }

    async def t_switch_space(self, name: str) -> dict:
        space = await space_service.find_space(self.session, self.ctx.user, name)
        await space_service.switch_space(self.session, self.ctx.user, space.id)
        self.ctx = await permissions.context(self.session, self.ctx.user, space.id)
        self.changed_space = True
        return {"active_space": space.name, "role": self.ctx.role.value}

    async def t_summarize(self, period: str = "today") -> dict:
        now = timeutil.now_utc()
        today = timeutil.to_local(now, self.tz).date()
        start, end = timeutil.local_day_bounds(today, self.tz)
        if period == "week":
            start = start - timedelta(days=6)
        sid = self.ctx.space.id
        created = await self.session.scalar(
            select(func.count(Task.id)).where(Task.space_id == sid, Task.created_at >= start, Task.created_at < end)
        )
        done = await self.session.scalars(
            select(Task).where(Task.space_id == sid, Task.completed_at >= start, Task.completed_at < end).limit(20)
        )
        overdue, overdue_total = await task_service.list_tasks(
            self.session, self.ctx, task_service.TaskFilter(view="overdue"), limit=10
        )
        due_today, today_total = await task_service.list_tasks(
            self.session, self.ctx, task_service.TaskFilter(view="today"), limit=10
        )
        _, open_total = await task_service.list_tasks(self.session, self.ctx, task_service.TaskFilter(view="open"))
        done_list = list(done.unique())
        return {
            "period": period,
            "from": self._local(start),
            "to": self._local(end),
            "created": created or 0,
            "completed": len(done_list),
            "completed_tasks": [self._task(t) for t in done_list],
            "overdue_total": overdue_total,
            "overdue": [self._task(t) for t in overdue],
            "due_today_total": today_total,
            "due_today": [self._task(t) for t in due_today],
            "open_total": open_total,
        }


async def execute_pending(session: AsyncSession, user: User, item: PendingAction) -> dict[str, Any]:
    ctx = await permissions.context(session, user, item.space_id)
    if item.action == "delete_task":
        title = await task_service.delete_task(session, ctx, item.args["task_id"])
        return {"deleted": [title]}
    ids = item.args["task_ids"]
    action = item.args["action"]
    done = []
    for task_id in ids:
        if action == "complete":
            task, _ = await task_service.complete_task(session, ctx, task_id)
        elif action == "cancel":
            task = await task_service.update_task(session, ctx, task_id, status=TaskStatus.cancelled)
            await task_service.cancel_reminders(session, task_id)
        elif action == "delete":
            done.append(await task_service.delete_task(session, ctx, task_id))
            continue
        elif action == "priority":
            task = await task_service.update_task(session, ctx, task_id, priority=item.args["priority"])
        elif action == "due_at":
            due = datetime.fromisoformat(item.args["due_at"])
            task = await task_service.update_task(session, ctx, task_id, due_at=due)
        else:
            raise Invalid("bad_action")
        done.append(task.title)
    return {action: done}
