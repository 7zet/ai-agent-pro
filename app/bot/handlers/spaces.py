from datetime import timedelta
from html import escape

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.render import service_error, space_title
from app.bot.states import SpaceInput
from app.bot.utils import safe_answer, safe_edit
from app.db.models import Role, SpaceType, User
from app.i18n import Translator
from app.services import permissions
from app.services import spaces as space_service
from app.services.errors import ServiceError
from app.services.permissions import Ctx, Perm

router = Router(name="spaces")
router.message.filter(F.chat.type == "private")
INVITE_TTL = timedelta(days=7)


class SpaceCb(CallbackData, prefix="s"):
    action: str
    id: int = 0


class MemberCb(CallbackData, prefix="sm"):
    action: str
    user: int
    role: str = ""


class InviteCb(CallbackData, prefix="si"):
    role: str


async def menu(session: AsyncSession, ctx: Ctx, _: Translator) -> tuple[str, InlineKeyboardMarkup]:
    members = await space_service.list_members(session, ctx.space.id)
    text = _(
        "space.menu",
        name=escape(space_title(ctx.space, _)),
        role=_(f"role.{ctx.role.value}"),
        count=len(members),
        group=_("space.group_linked") if ctx.space.linked_group_chat_id else "",
    )
    kb = InlineKeyboardBuilder()
    for space, _role in await space_service.user_spaces(session, ctx.user):
        mark = "✓ " if space.id == ctx.space.id else ""
        kb.button(
            text=f"{mark}{space_title(space, _)}"[:40], callback_data=SpaceCb(action="switch", id=space.id)
        )
    kb.adjust(2)
    actions = InlineKeyboardBuilder()
    actions.button(text=_("space.btn.create"), callback_data=SpaceCb(action="create"))
    if ctx.is_team:
        actions.button(text=_("space.btn.members"), callback_data=SpaceCb(action="members"))
        if ctx.can(Perm.invite):
            actions.button(text=_("space.btn.invite"), callback_data=SpaceCb(action="invite"))
        if ctx.can(Perm.manage_space):
            actions.button(text=_("space.btn.rename"), callback_data=SpaceCb(action="rename"))
            actions.button(text=_("space.btn.link"), callback_data=SpaceCb(action="link"))
        if ctx.role == Role.owner:
            actions.button(text=_("space.btn.delete"), callback_data=SpaceCb(action="delete"))
        else:
            actions.button(text=_("space.btn.leave"), callback_data=SpaceCb(action="leave"))
    actions.adjust(2)
    kb.attach(actions)
    return text, kb.as_markup()


@router.message(Command("space"))
async def cmd_space(message: Message, session: AsyncSession, ctx: Ctx, _: Translator) -> None:
    text, markup = await menu(session, ctx, _)
    await message.answer(text, reply_markup=markup)


async def _refresh(call: CallbackQuery, session: AsyncSession, user: User, _: Translator) -> None:
    space = await space_service.active_space(session, user)
    ctx = await permissions.context(session, user, space.id)
    text, markup = await menu(session, ctx, _)
    await safe_edit(call, text, markup)


@router.callback_query(SpaceCb.filter(F.action == "switch"))
async def cb_switch(
    call: CallbackQuery, callback_data: SpaceCb, session: AsyncSession, user: User, _: Translator
) -> None:
    try:
        space = await space_service.switch_space(session, user, callback_data.id)
    except ServiceError as exc:
        await safe_answer(call, service_error(exc, _), alert=True)
        return
    await safe_answer(
        call, _("space.switched", name=space_title(space, _)).replace("<b>", "").replace("</b>", "")
    )
    await _refresh(call, session, user, _)


@router.callback_query(SpaceCb.filter(F.action.in_({"create", "rename"})))
async def cb_ask_name(call: CallbackQuery, callback_data: SpaceCb, state: FSMContext, _: Translator) -> None:
    await state.set_state(SpaceInput.name)
    await state.update_data(mode=callback_data.action)
    await safe_answer(call)
    await call.message.answer(_("space.ask_name"))


@router.message(SpaceInput.name, F.text)
async def on_space_name(
    message: Message, state: FSMContext, session: AsyncSession, user: User, ctx: Ctx, _: Translator
) -> None:
    mode = (await state.get_data()).get("mode")
    await state.clear()
    try:
        if mode == "rename":
            space = await space_service.rename_space(session, ctx, message.text)
            await message.answer(_("space.renamed", name=escape(space.name)))
        else:
            space = await space_service.create_space(session, user, message.text)
            await message.answer(_("space.created", name=escape(space.name)))
    except ServiceError as exc:
        await message.answer(service_error(exc, _))


@router.callback_query(SpaceCb.filter(F.action == "members"))
async def cb_members(call: CallbackQuery, session: AsyncSession, ctx: Ctx, _: Translator) -> None:
    members = await space_service.list_members(session, ctx.space.id)
    lines = [_("space.members", name=escape(ctx.space.name))]
    kb = InlineKeyboardBuilder()
    for m in members:
        lines.append(_("space.member_line", name=escape(m.user.display_name), role=_(f"role.{m.role.value}")))
        if ctx.can(Perm.invite) and m.role != Role.owner and m.user_id != ctx.user.id:
            kb.button(text=m.user.display_name[:40], callback_data=MemberCb(action="open", user=m.user_id))
    kb.button(text=_("btn.back"), callback_data=SpaceCb(action="menu"))
    kb.adjust(1)
    await safe_edit(call, "\n".join(lines), kb.as_markup())
    await safe_answer(call)


@router.callback_query(SpaceCb.filter(F.action == "menu"))
async def cb_menu(call: CallbackQuery, session: AsyncSession, user: User, _: Translator) -> None:
    await safe_answer(call)
    await _refresh(call, session, user, _)


@router.callback_query(MemberCb.filter(F.action == "open"))
async def cb_member(
    call: CallbackQuery, callback_data: MemberCb, session: AsyncSession, ctx: Ctx, _: Translator
) -> None:
    member = await space_service.get_membership(session, ctx.space.id, callback_data.user)
    if member is None:
        await safe_answer(call, _("err.member_not_found"), alert=True)
        return
    kb = InlineKeyboardBuilder()
    if ctx.can(Perm.manage_roles):
        for role in (Role.admin, Role.member, Role.viewer):
            mark = "✓ " if member.role == role else ""
            kb.button(
                text=mark + _(f"role.{role.value}"),
                callback_data=MemberCb(action="role", user=member.user_id, role=role.value),
            )
    kb.button(text=_("space.btn.remove"), callback_data=MemberCb(action="remove", user=member.user_id))
    kb.button(text=_("btn.back"), callback_data=SpaceCb(action="members"))
    kb.adjust(3, 1, 1)
    text = _("space.member_menu", name=escape(member.user.display_name), role=_(f"role.{member.role.value}"))
    await safe_edit(call, text, kb.as_markup())
    await safe_answer(call)


@router.callback_query(MemberCb.filter(F.action.in_({"role", "remove"})))
async def cb_member_action(
    call: CallbackQuery, callback_data: MemberCb, session: AsyncSession, ctx: Ctx, _: Translator
) -> None:
    try:
        if callback_data.action == "role":
            await space_service.set_role(session, ctx, callback_data.user, Role(callback_data.role))
            note = _("space.role_set")
        else:
            await space_service.remove_member(session, ctx, callback_data.user)
            note = _("space.member_removed")
    except (ServiceError, ValueError) as exc:
        await safe_answer(call, service_error(exc, _), alert=True)
        return
    await safe_answer(call, note)
    await cb_members(call, session, ctx, _)


@router.callback_query(SpaceCb.filter(F.action == "invite"))
async def cb_invite(call: CallbackQuery, ctx: Ctx, _: Translator) -> None:
    kb = InlineKeyboardBuilder()
    roles = [Role.member, Role.viewer] + ([Role.admin] if ctx.role == Role.owner else [])
    for role in roles:
        kb.button(text=_(f"role.{role.value}"), callback_data=InviteCb(role=role.value))
    kb.button(text=_("btn.back"), callback_data=SpaceCb(action="menu"))
    kb.adjust(len(roles), 1)
    await safe_edit(call, _("invite.choose_role"), kb.as_markup())
    await safe_answer(call)


@router.callback_query(InviteCb.filter())
async def cb_invite_role(
    call: CallbackQuery, callback_data: InviteCb, bot: Bot, session: AsyncSession, ctx: Ctx, _: Translator
) -> None:
    try:
        invite = await space_service.create_invite(session, ctx, Role(callback_data.role), ttl=INVITE_TTL)
    except (ServiceError, ValueError) as exc:
        await safe_answer(call, service_error(exc, _), alert=True)
        return
    me = await bot.me()
    link = f"https://t.me/{me.username}?start=inv_{invite.code}"
    await safe_answer(call)
    await call.message.answer(
        _("invite.link", role=_(f"role.{invite.role.value}"), days=INVITE_TTL.days, link=link)
    )


@router.callback_query(SpaceCb.filter(F.action == "link"))
async def cb_link_help(call: CallbackQuery, _: Translator) -> None:
    await safe_answer(call)
    await call.message.answer(_("link.howto"))


def _confirm_kb(action: str, space_id: int, _: Translator) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=_("btn.yes"), callback_data=SpaceCb(action=f"{action}_yes", id=space_id))
    kb.button(text=_("btn.no"), callback_data=SpaceCb(action="menu"))
    return kb.as_markup()


@router.callback_query(SpaceCb.filter(F.action.in_({"delete", "leave"})))
async def cb_confirm(call: CallbackQuery, callback_data: SpaceCb, ctx: Ctx, _: Translator) -> None:
    key = "space.delete_confirm" if callback_data.action == "delete" else "space.leave_confirm"
    await safe_edit(
        call, _(key, name=escape(ctx.space.name)), _confirm_kb(callback_data.action, ctx.space.id, _)
    )
    await safe_answer(call)


@router.callback_query(SpaceCb.filter(F.action.in_({"delete_yes", "leave_yes"})))
async def cb_confirmed(
    call: CallbackQuery, callback_data: SpaceCb, session: AsyncSession, user: User, ctx: Ctx, _: Translator
) -> None:
    if callback_data.id != ctx.space.id:
        await safe_answer(call, _("err.space_not_found"), alert=True)
        return
    try:
        if callback_data.action == "delete_yes":
            name = await space_service.delete_space(session, ctx)
            note = _("space.deleted", name=name)
        else:
            await space_service.leave_space(session, ctx)
            note = _("space.left")
    except ServiceError as exc:
        await safe_answer(call, service_error(exc, _), alert=True)
        return
    await safe_answer(call, note)
    await _refresh(call, session, user, _)


group_router = Router(name="groups")
group_router.message.filter(F.chat.type.in_({"group", "supergroup"}))


@group_router.message(Command("link"))
async def group_link(message: Message, session: AsyncSession, ctx: Ctx, _: Translator) -> None:
    if ctx.space.type == SpaceType.personal:
        await message.reply(_("err.personal_space_protected"))
        return
    try:
        space = await space_service.link_group(session, ctx, message.chat.id)
    except ServiceError as exc:
        await message.reply(service_error(exc, _))
        return
    await message.reply(_("link.done", name=escape(space.name)))


@group_router.message(Command("unlink"))
async def group_unlink(message: Message, session: AsyncSession, ctx: Ctx, _: Translator) -> None:
    try:
        space = await space_service.unlink_group(session, message.chat.id, ctx)
    except ServiceError as exc:
        await message.reply(service_error(exc, _))
        return
    await message.reply(_("link.removed", name=escape(space.name)) if space else _("link.none"))


@group_router.my_chat_member()
async def bot_membership(event, session: AsyncSession) -> None:
    if event.new_chat_member.status in ("left", "kicked"):
        await space_service.unlink_group(session, event.chat.id)
