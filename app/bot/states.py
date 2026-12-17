from aiogram.fsm.state import State, StatesGroup


class NewTask(StatesGroup):
    title = State()
    description = State()
    due = State()
    priority = State()
    assignee = State()


class EditTask(StatesGroup):
    value = State()
    due = State()


class ReminderInput(StatesGroup):
    when = State()


class SpaceInput(StatesGroup):
    name = State()


class SettingsInput(StatesGroup):
    timezone = State()
    quiet = State()
    digest = State()
