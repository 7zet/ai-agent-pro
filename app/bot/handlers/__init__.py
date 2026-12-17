from aiogram import Router

from app.bot.handlers import common, spaces, tasks


def build_router() -> Router:
    root = Router(name="root")
    root.include_router(common.router)
    root.include_router(tasks.router)
    root.include_router(spaces.router)
    root.include_router(spaces.group_router)
    return root
