from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Role, Space, SpaceMember, SpaceType, User


async def get_by_telegram_id(session: AsyncSession, telegram_id: int) -> User | None:
    return await session.scalar(select(User).where(User.telegram_id == telegram_id))


async def get_or_create(
    session: AsyncSession,
    telegram_id: int,
    username: str | None,
    full_name: str,
    language: str = "uz",
    timezone: str = "Asia/Tashkent",
) -> tuple[User, bool]:
    user = await get_by_telegram_id(session, telegram_id)
    if user:
        if user.username != username or user.full_name != full_name:
            user.username = username
            user.full_name = full_name
        return user, False

    user = User(
        telegram_id=telegram_id,
        username=username,
        full_name=full_name,
        language=language,
        timezone=timezone,
    )
    session.add(user)
    await session.flush()

    personal = Space(name="Personal", type=SpaceType.personal, owner_id=user.id)
    session.add(personal)
    await session.flush()
    session.add(SpaceMember(space_id=personal.id, user_id=user.id, role=Role.owner))
    user.active_space_id = personal.id
    await session.flush()
    return user, True


async def personal_space(session: AsyncSession, user: User) -> Space:
    space = await session.scalar(
        select(Space).where(Space.owner_id == user.id, Space.type == SpaceType.personal)
    )
    if space is None:
        space = Space(name="Personal", type=SpaceType.personal, owner_id=user.id)
        session.add(space)
        await session.flush()
        session.add(SpaceMember(space_id=space.id, user_id=user.id, role=Role.owner))
        await session.flush()
    return space


async def update_settings(session: AsyncSession, user: User, **fields: object) -> User:
    allowed = {
        "language",
        "timezone",
        "voice_enabled",
        "call_enabled",
        "quiet_start",
        "quiet_end",
        "quiet_allow_urgent",
        "digest_time",
    }
    for key, value in fields.items():
        if key in allowed:
            setattr(user, key, value)
    await session.flush()
    return user
