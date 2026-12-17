from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Role, Space, SpaceMember, SpaceType, Task, User
from app.services.errors import Forbidden, NotFound


class Perm(StrEnum):
    view = "view"
    create_task = "create_task"
    assign_others = "assign_others"
    edit_any_task = "edit_any_task"
    invite = "invite"
    manage_space = "manage_space"
    manage_roles = "manage_roles"
    delete_space = "delete_space"


ROLE_PERMS: dict[Role, set[Perm]] = {
    Role.owner: set(Perm),
    Role.admin: {
        Perm.view,
        Perm.create_task,
        Perm.assign_others,
        Perm.edit_any_task,
        Perm.invite,
        Perm.manage_space,
    },
    Role.member: {Perm.view, Perm.create_task, Perm.assign_others},
    Role.viewer: {Perm.view},
}


@dataclass(slots=True)
class Ctx:
    user: User
    space: Space
    role: Role

    def can(self, perm: Perm) -> bool:
        return perm in ROLE_PERMS[self.role]

    def require(self, perm: Perm) -> None:
        if not self.can(perm):
            raise Forbidden(perm=perm.value)

    @property
    def is_team(self) -> bool:
        return self.space.type == SpaceType.team

    def can_edit_task(self, task: Task) -> bool:
        if task.space_id != self.space.id:
            return False
        if self.can(Perm.edit_any_task):
            return True
        if not self.can(Perm.create_task):
            return False
        return self.user.id in (task.creator_id, task.assignee_id)

    def can_delete_task(self, task: Task) -> bool:
        if task.space_id != self.space.id:
            return False
        return self.can(Perm.edit_any_task) or (
            self.can(Perm.create_task) and task.creator_id == self.user.id
        )


async def context(session: AsyncSession, user: User, space_id: int) -> Ctx:
    member = await session.scalar(
        select(SpaceMember).where(SpaceMember.space_id == space_id, SpaceMember.user_id == user.id)
    )
    space = await session.get(Space, space_id) if member else None
    if member is None or space is None:
        raise NotFound("space_not_found")
    return Ctx(user=user, space=space, role=member.role)
