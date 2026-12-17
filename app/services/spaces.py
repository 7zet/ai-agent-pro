from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Space, SpaceMember, User
from app.services import users as user_service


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
