from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.db.models import Priority, SpaceMember, Task
from app.i18n import Translator


class TaskCb(CallbackData, prefix="t"):
    action: str
    id: int


class ListCb(CallbackData, prefix="tl"):
    view: str
    page: int = 0


class EditCb(CallbackData, prefix="te"):
    id: int
    field: str


class PrioCb(CallbackData, prefix="tp"):
    id: int
    value: str


class AssignCb(CallbackData, prefix="ta"):
    id: int
    user: int


class RemindCb(CallbackData, prefix="tr"):
    id: int
    preset: str


class DueCb(CallbackData, prefix="td"):
    preset: str


class NewCb(CallbackData, prefix="tn"):
    step: str
    value: str


def task_kb(task: Task, _: Translator) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    if task.is_open:
        kb.button(text=_("btn.done"), callback_data=TaskCb(action="done", id=task.id))
        kb.button(text=_("btn.edit"), callback_data=TaskCb(action="edit", id=task.id))
        kb.button(text=_("btn.assign"), callback_data=TaskCb(action="assign", id=task.id))
        kb.button(text=_("btn.remind"), callback_data=TaskCb(action="remind", id=task.id))
        kb.button(text=_("btn.delete"), callback_data=TaskCb(action="del", id=task.id))
        kb.adjust(2, 2, 1)
    else:
        kb.button(text=_("btn.delete"), callback_data=TaskCb(action="del", id=task.id))
    return kb.as_markup()


def confirm_delete_kb(task_id: int, _: Translator) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=_("btn.yes"), callback_data=TaskCb(action="del_yes", id=task_id))
    kb.button(text=_("btn.no"), callback_data=TaskCb(action="view", id=task_id))
    return kb.as_markup()


VIEWS = ("today", "overdue", "open", "done")


def list_kb(tasks: list[Task], view: str, page: int, pages: int, _: Translator) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for task in tasks:
        kb.button(text=f"#{task.id} {task.title[:40]}", callback_data=TaskCb(action="view", id=task.id))
    kb.adjust(1)
    nav = InlineKeyboardBuilder()
    if page > 0:
        nav.button(text="◀️", callback_data=ListCb(view=view, page=page - 1))
    if pages > 1:
        nav.button(text=f"{page + 1}/{pages}", callback_data=ListCb(view=view, page=page))
    if page + 1 < pages:
        nav.button(text="▶️", callback_data=ListCb(view=view, page=page + 1))
    tabs = InlineKeyboardBuilder()
    for v in VIEWS:
        label = _(f"tasks.tab.{v}")
        tabs.button(text=f"• {label}" if v == view else label, callback_data=ListCb(view=v, page=0))
    kb.attach(nav)
    kb.attach(tabs)
    return kb.as_markup()


def edit_fields_kb(task_id: int, _: Translator) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for field in ("title", "description", "due", "priority"):
        kb.button(text=_(f"edit.f.{field}"), callback_data=EditCb(id=task_id, field=field))
    kb.button(text=_("btn.back"), callback_data=TaskCb(action="view", id=task_id))
    kb.adjust(2, 2, 1)
    return kb.as_markup()


def priority_kb(task_id: int, _: Translator) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for p in Priority:
        kb.button(text=_(f"prio.{p.value}"), callback_data=PrioCb(id=task_id, value=p.value))
    kb.adjust(2)
    return kb.as_markup()


def assign_kb(task_id: int, members: list[SpaceMember], _: Translator) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for m in members:
        kb.button(text=m.user.display_name[:40], callback_data=AssignCb(id=task_id, user=m.user_id))
    kb.button(text=_("btn.back"), callback_data=TaskCb(action="view", id=task_id))
    kb.adjust(1)
    return kb.as_markup()


def remind_kb(task: Task, _: Translator) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    presets = ["at_due", "m10", "h1", "d1"] if task.due_at else []
    presets += ["in1h", "tomorrow9", "custom"]
    for p in presets:
        label = _("btn.custom") if p == "custom" else _(f"remind.{p}")
        kb.button(text=label, callback_data=RemindCb(id=task.id, preset=p))
    kb.button(text=_("btn.back"), callback_data=TaskCb(action="view", id=task.id))
    kb.adjust(2)
    return kb.as_markup()


def due_kb(_: Translator, with_none: bool = True) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=_("btn.today18"), callback_data=DueCb(preset="today18"))
    kb.button(text=_("btn.tomorrow9"), callback_data=DueCb(preset="tomorrow9"))
    if with_none:
        kb.button(text=_("btn.no_due"), callback_data=DueCb(preset="none"))
    kb.adjust(2, 1)
    return kb.as_markup()


def new_step_kb(step: str, options: list[tuple[str, str]]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for value, label in options:
        kb.button(text=label, callback_data=NewCb(step=step, value=value))
    kb.adjust(2)
    return kb.as_markup()


class RemCb(CallbackData, prefix="rm"):
    action: str
    id: int
    minutes: int = 0


def reminder_kb(reminder_id: int, _: Translator) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=_("rem.btn.done"), callback_data=RemCb(action="done", id=reminder_id))
    kb.button(text=_("rem.btn.10m"), callback_data=RemCb(action="snooze", id=reminder_id, minutes=10))
    kb.button(text=_("rem.btn.1h"), callback_data=RemCb(action="snooze", id=reminder_id, minutes=60))
    kb.adjust(1, 2)
    return kb.as_markup()
