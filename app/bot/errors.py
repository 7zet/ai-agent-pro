import logging

from aiogram import Router
from aiogram.types import ErrorEvent

from app.i18n import t

log = logging.getLogger("bot.errors")
router = Router(name="errors")


@router.errors()
async def on_error(event: ErrorEvent) -> bool:
    update = event.update
    log.exception("update %s failed", update.update_id, exc_info=event.exception)
    target = update.message or (update.callback_query.message if update.callback_query else None)
    lang = None
    if update.message and update.message.from_user:
        lang = update.message.from_user.language_code
    try:
        if update.callback_query:
            await update.callback_query.answer(t(lang, "error.generic"), show_alert=True)
        elif target is not None:
            await target.answer(t(lang, "error.generic"))
    except Exception:
        log.warning("could not notify user about error")
    return True
