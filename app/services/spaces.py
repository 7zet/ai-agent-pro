import re
import secrets
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Invite, Role, Space, SpaceMember, SpaceType, User
from app.services import timeutil
from app.services import users as user_service
from app.services.errors import Ambiguous, Forbidden, Invalid, NotFound
from app.services.permissions import Ctx, Perm, context

MAX_SPACES_PER_USER = 20


async def get_membership(session: AsyncSession, space_id: int, user_id: int) -> SpaceMember | None:
    return await session.scalar(
        select(SpaceMember).where(SpaceMember.space_id == space_id, SpaceMember.user_id == user_id)
    )


async def active_space(session: AsyncSession, user: User) -> Space:
    if user.active_space_id:
        member = await get_membership(session, user.active_space_id, user.id)
        if member:
            space = await session.get(Space, user.active_space_id)
            if space:
                return space
    space = await user_service.personal_space(session, user)
    user.active_space_id = space.id
    await session.flush()
    return space


async def list_members(session: AsyncSession, space_id: int) -> list[SpaceMember]:
    rows = await session.scalars(
        select(SpaceMember).where(SpaceMember.space_id == space_id).order_by(SpaceMember.joined_at)
    )
    return list(rows.unique())


async def user_spaces(session: AsyncSession, user: User) -> list[tuple[Space, Role]]:
    rows = await session.execute(
        select(Space, SpaceMember.role)
        .join(SpaceMember, SpaceMember.space_id == Space.id)
        .where(SpaceMember.user_id == user.id)
        .order_by(Space.type.desc(), Space.created_at)
    )
    return [(space, role) for space, role in rows.all()]


def _clean_name(name: str) -> str:
    name = (name or "").strip()
    if not name:
        raise Invalid("empty_name")
    return name[:100]


async def create_space(session: AsyncSession, user: User, name: str) -> Space:
    owned = await session.scalar(select(func.count(Space.id)).where(Space.owner_id == user.id)) or 0
    if owned >= MAX_SPACES_PER_USER:
        raise Invalid("too_many_spaces")
    space = Space(name=_clean_name(name), type=SpaceType.team, owner_id=user.id)
    session.add(space)
    await session.flush()
    session.add(SpaceMember(space_id=space.id, user_id=user.id, role=Role.owner))
    user.active_space_id = space.id
    await session.flush()
    return space


async def switch_space(session: AsyncSession, user: User, space_id: int) -> Space:
    member = await get_membership(session, space_id, user.id)
    space = await session.get(Space, space_id) if member else None
    if space is None:
        raise NotFound("space_not_found")
    user.active_space_id = space.id
    await session.flush()
    return space


async def find_space(session: AsyncSession, user: User, name: str) -> Space:
    query = name.strip().lower()
    spaces = [s for s, _ in await user_spaces(session, user)]
    exact = [s for s in spaces if s.name.lower() == query]
    if len(exact) == 1:
        return exact[0]
    partial = exact or [s for s in spaces if query in s.name.lower()]
    if not partial:
        raise NotFound("space_not_found")
    if len(partial) > 1:
        raise Ambiguous("space_ambiguous", options=[s.name for s in partial])
    return partial[0]


async def rename_space(session: AsyncSession, ctx: Ctx, name: str) -> Space:
    ctx.require(Perm.manage_space)
    ctx.space.name = _clean_name(name)
    await session.flush()
    return ctx.space


async def delete_space(session: AsyncSession, ctx: Ctx) -> str:
    ctx.require(Perm.delete_space)
    if ctx.space.type == SpaceType.personal:
        raise Invalid("personal_space_protected")
    name = ctx.space.name
    await session.delete(ctx.space)
    await session.flush()
    return name


async def leave_space(session: AsyncSession, ctx: Ctx) -> None:
    if ctx.space.type == SpaceType.personal:
        raise Invalid("personal_space_protected")
    if ctx.role == Role.owner:
        raise Invalid("owner_cannot_leave")
    member = await get_membership(session, ctx.space.id, ctx.user.id)
    if member:
        await session.delete(member)
    ctx.user.active_space_id = None
    await session.flush()


async def create_invite(
    session: AsyncSession,
    ctx: Ctx,
    role: Role = Role.member,
    ttl: timedelta | None = timedelta(days=7),
    max_uses: int | None = None,
) -> Invite:
    ctx.require(Perm.invite)
    if ctx.space.type == SpaceType.personal:
        raise Invalid("personal_space_protected")
    role = Role(role)
    if role == Role.owner or (role == Role.admin and ctx.role != Role.owner):
        raise Forbidden("forbidden")
    invite = Invite(
        space_id=ctx.space.id,
        code=secrets.token_urlsafe(12),
        role=role,
        created_by=ctx.user.id,
        expires_at=timeutil.now_utc() + ttl if ttl else None,
        max_uses=max_uses,
    )
    session.add(invite)
    await session.flush()
    return invite


async def accept_invite(session: AsyncSession, user: User, code: str, now: datetime | None = None) -> Space:
    now = now or timeutil.now_utc()
    invite = await session.scalar(select(Invite).where(Invite.code == code).with_for_update())
    if invite is None:
        raise NotFound("invite_invalid")
    if invite.expires_at and invite.expires_at < now:
        raise Invalid("invite_expired")
    space = await session.get(Space, invite.space_id)
    if space is None:
        raise NotFound("invite_invalid")
    if await get_membership(session, space.id, user.id):
        user.active_space_id = space.id
        await session.flush()
        return space
    if invite.max_uses is not None and invite.uses >= invite.max_uses:
        raise Invalid("invite_used_up")
    invite.uses += 1
    session.add(SpaceMember(space_id=space.id, user_id=user.id, role=invite.role))
    user.active_space_id = space.id
    await session.flush()
    return space


async def set_role(session: AsyncSession, ctx: Ctx, user_id: int, role: Role) -> SpaceMember:
    ctx.require(Perm.manage_roles)
    role = Role(role)
    if role == Role.owner:
        raise Forbidden("forbidden")
    member = await get_membership(session, ctx.space.id, user_id)
    if member is None:
        raise NotFound("member_not_found")
    if member.role == Role.owner:
        raise Forbidden("forbidden")
    member.role = role
    await session.flush()
    return member


async def remove_member(session: AsyncSession, ctx: Ctx, user_id: int) -> None:
    ctx.require(Perm.invite)
    member = await get_membership(session, ctx.space.id, user_id)
    if member is None:
        raise NotFound("member_not_found")
    if member.role == Role.owner or user_id == ctx.user.id:
        raise Forbidden("forbidden")
    if member.role == Role.admin and ctx.role != Role.owner:
        raise Forbidden("forbidden")
    await session.delete(member)
    await session.flush()


async def link_group(session: AsyncSession, ctx: Ctx, chat_id: int) -> Space:
    ctx.require(Perm.manage_space)
    if ctx.space.type == SpaceType.personal:
        raise Invalid("personal_space_protected")
    taken = await session.scalar(select(Space).where(Space.linked_group_chat_id == chat_id))
    if taken and taken.id != ctx.space.id:
        raise Invalid("group_taken")
    ctx.space.linked_group_chat_id = chat_id
    await session.flush()
    return ctx.space


async def unlink_group(session: AsyncSession, chat_id: int, ctx: Ctx | None = None) -> Space | None:
    space = await session.scalar(select(Space).where(Space.linked_group_chat_id == chat_id))
    if space is None:
        return None
    if ctx is not None:
        group_ctx = await context(session, ctx.user, space.id)
        group_ctx.require(Perm.manage_space)
    space.linked_group_chat_id = None
    await session.flush()
    return space


async def find_members(session: AsyncSession, space_id: int, query: str) -> list[SpaceMember]:
    members = await list_members(session, space_id)
    handle = re.search(r"@(\w{3,})", query)
    if handle:
        by_handle = [m for m in members if (m.user.username or "").lower() == handle.group(1).lower()]
        if by_handle:
            return by_handle
    q = re.sub(r"[^\w\s'’-]", " ", query).strip().lower()
    q = " ".join(q.split())
    if not q:
        return []
    exact = [m for m in members if (m.user.username or "").lower() == q or m.user.full_name.lower() == q]
    if exact:
        return exact
    tokens = q.split()
    return [m for m in members if all(t in f"{m.user.full_name} {m.user.username or ''}".lower() for t in tokens)]


async def resolve_member(session: AsyncSession, space_id: int, query: str) -> User:
    found = await find_members(session, space_id, query)
    if not found:
        raise NotFound("member_not_found", query=query)
    if len(found) > 1:
        raise Ambiguous(
            "member_ambiguous",
            options=[
                f"{m.user.full_name} (@{m.user.username})" if m.user.username else m.user.full_name for m in found
            ],
        )
    return found[0].user
