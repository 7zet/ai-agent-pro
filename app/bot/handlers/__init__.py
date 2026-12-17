from aiogram import Router

from app.bot.handlers import common


def build_router() -> Router:
    root = Router(name="root")
    root.include_router(common.router)
    return root
