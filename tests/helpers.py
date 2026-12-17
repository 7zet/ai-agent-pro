from app.db.models import Role, Space, SpaceMember, SpaceType
from app.services import permissions


async def team(session, owner, *others, name="Team"):
    space = Space(name=name, type=SpaceType.team, owner_id=owner.id)
    session.add(space)
    await session.flush()
    session.add(SpaceMember(space_id=space.id, user_id=owner.id, role=Role.owner))
    for user, role in others:
        session.add(SpaceMember(space_id=space.id, user_id=user.id, role=role))
    await session.flush()
    return space


async def ctx(session, user, space):
    return await permissions.context(session, user, space.id)
