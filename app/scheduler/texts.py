from html import escape

from app.db.models import Reminder, Task, User
from app.i18n import Translator, duration
from app.services import timeutil


def _when(task: Task, user: User, prefix: str) -> str:
    _ = Translator(user.language)
    if task.due_at is None:
        return ""
    delta = (task.due_at - timeutil.now_utc()).total_seconds()
    if abs(delta) < 90:
        return _(f"{prefix}_now")
    key = f"{prefix}_in" if delta > 0 else f"{prefix}_passed"
    return _(key, delta=duration(user.language, delta))


def reminder_text(reminder: Reminder) -> str:
    task, user = reminder.task, reminder.user
    _ = Translator(user.language)
    lines = [_("rem.title"), "", f"📌 <b>#{task.id} {escape(task.title)}</b>"]
    if task.due_at:
        lines.append(f"🕒 {timeutil.fmt(task.due_at, user.timezone)} · {_when(task, user, 'rem.due')}")
    return "\n".join(lines)


def spoken_text(reminder: Reminder) -> str:
    task, user = reminder.task, reminder.user
    _ = Translator(user.language)
    name = (user.full_name or "").split(" ")[0] or user.display_name
    return _("rem.voice", name=name, title=task.title, when=_when(task, user, "rem.voice_due")).strip()
