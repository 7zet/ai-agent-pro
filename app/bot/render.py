import re
from html import escape

from app.db.models import Reminder, Space, SpaceType, Task, User
from app.i18n import Translator
from app.services import timeutil


def task_card(task: Task, viewer: User, _: Translator, reminders: list[Reminder] | None = None) -> str:
    tz = viewer.timezone
    lines = [_("task.card", id=task.id, title=escape(task.title))]
    if task.description:
        lines.append(f"<i>{escape(task.description)}</i>")
    lines.append("")
    if task.due_at:
        due = _("task.due", due=timeutil.fmt(task.due_at, tz))
        if task.is_open and task.due_at < timeutil.now_utc():
            due += _("task.overdue")
        lines.append(due)
    if task.assignee:
        lines.append(_("task.assignee", name=escape(task.assignee.display_name)))
    lines.append(_("task.priority", priority=_(f"prio.{task.priority.value}")))
    lines.append(_("task.status", status=_(f"status.{task.status.value}")))
    if task.recurrence:
        lines.append(_("task.recurrence", rule=escape(task.recurrence)))
    if reminders:
        items = ", ".join(f"{timeutil.fmt(r.remind_at, tz)} ({r.channel.value})" for r in reminders[:5])
        lines.append(_("task.reminders", items=items))
    return "\n".join(lines)


PRIO_ICON = {"low": "▫️", "medium": "🔹", "high": "🔸", "urgent": "🔥"}


def task_line(task: Task, viewer: User) -> str:
    icon = "✅" if task.status.value == "done" else PRIO_ICON[task.priority.value]
    due = ""
    if task.due_at:
        due = f" · {timeutil.fmt(task.due_at, viewer.timezone)}"
        if task.is_open and task.due_at < timeutil.now_utc():
            due += " ⚠️"
    who = f" · {escape(task.assignee.display_name)}" if task.assignee and task.assignee_id != viewer.id else ""
    return f"{icon} <b>#{task.id}</b> {escape(task.title)}{due}{who}"


def service_error(exc: Exception, _: Translator) -> str:
    code = getattr(exc, "code", "error")
    text = _(f"err.{code}")
    return text if not text.startswith("err.") else _("error.generic")


def space_title(space: Space, _: Translator) -> str:
    return _("space.personal") if space.type == SpaceType.personal else space.name


_BOLD = re.compile(r"\*\*(.+?)\*\*|__(.+?)__")
_HEADING = re.compile(r"^#{1,6}\s+", re.M)


def agent_text(text: str) -> str:
    text = escape(_HEADING.sub("", text))
    return _BOLD.sub(lambda m: f"<b>{m.group(1) or m.group(2)}</b>", text)
