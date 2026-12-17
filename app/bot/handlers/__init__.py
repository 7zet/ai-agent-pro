from aiogram import Router

from app.bot.handlers import agent, common, reminders, settings, spaces, tasks


def build_router() -> Router:
    root = Router(name="root")
    root.include_router(common.router)
    root.include_router(tasks.router)
    root.include_router(reminders.router)
    root.include_router(settings.router)
    root.include_router(spaces.router)
    root.include_router(spaces.group_router)
    root.include_router(agent.router)
    return root
