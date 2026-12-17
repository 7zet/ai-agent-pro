from aiogram import Router

from app.bot.handlers import common, tasks


def build_router() -> Router:
    root = Router(name="root")
    root.include_router(common.router)
    root.include_router(tasks.router)
    return root
