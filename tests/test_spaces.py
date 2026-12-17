from datetime import timedelta

import pytest

from app.db.models import Role, SpaceType
from app.services import spaces as svc
from app.services import tasks as task_svc
from app.services import timeutil
from app.services.errors import Ambiguous, Forbidden, Invalid, NotFound
from tests.helpers import ctx


async def test_create_and_switch(session, make_user):
    u = await make_user()
    space = await svc.create_space(session, u, "  Marketing  ")
    assert space.name == "Marketing" and space.type == SpaceType.team
    assert (await svc.active_space(session, u)).id == space.id
    spaces = await svc.user_spaces(session, u)
    assert {s.type for s, _ in spaces} == {SpaceType.personal, SpaceType.team}
    personal = next(s for s, _ in spaces if s.type == SpaceType.personal)
    await svc.switch_space(session, u, personal.id)
    assert (await svc.active_space(session, u)).id == personal.id


async def test_cannot_switch_to_foreign_space(session, make_user):
    a, b = await make_user(), await make_user()
    space = await svc.create_space(session, a, "A")
    with pytest.raises(NotFound):
        await svc.switch_space(session, b, space.id)


async def test_invite_flow(session, make_user):
    owner, guest, late = await make_user("Owner"), await make_user("Guest"), await make_user("Late")
    space = await svc.create_space(session, owner, "Dev")
    c = await ctx(session, owner, space)
    invite = await svc.create_invite(session, c, Role.member, max_uses=1)
    joined = await svc.accept_invite(session, guest, invite.code)
    assert joined.id == space.id
    assert (await svc.get_membership(session, space.id, guest.id)).role == Role.member
    assert (await svc.active_space(session, guest)).id == space.id
    await svc.accept_invite(session, guest, invite.code)
    with pytest.raises(Invalid):
        await svc.accept_invite(session, late, invite.code)
    with pytest.raises(NotFound):
        await svc.accept_invite(session, late, "nope")


async def test_invite_expiry(session, make_user):
    owner, guest = await make_user(), await make_user()
    space = await svc.create_space(session, owner, "Dev")
    invite = await svc.create_invite(session, await ctx(session, owner, space), ttl=timedelta(hours=1))
    with pytest.raises(Invalid):
        await svc.accept_invite(session, guest, invite.code, now=timeutil.now_utc() + timedelta(hours=2))


async def test_invite_permissions(session, make_user):
    owner, admin, member = await make_user(), await make_user(), await make_user()
    space = await svc.create_space(session, owner, "Dev")
    co = await ctx(session, owner, space)
    await svc.accept_invite(session, admin, (await svc.create_invite(session, co, Role.admin)).code)
    await svc.accept_invite(session, member, (await svc.create_invite(session, co, Role.member)).code)
    ca, cm = await ctx(session, admin, space), await ctx(session, member, space)
    with pytest.raises(Forbidden):
        await svc.create_invite(session, cm)
    with pytest.raises(Forbidden):
        await svc.create_invite(session, ca, Role.admin)
    with pytest.raises(Forbidden):
        await svc.create_invite(session, co, Role.owner)
    await svc.create_invite(session, ca, Role.viewer)
    personal = next(s for s, _ in await svc.user_spaces(session, owner) if s.type == SpaceType.personal)
    with pytest.raises(Invalid):
        await svc.create_invite(session, await ctx(session, owner, personal))


async def test_roles_and_removal(session, make_user):
    owner, admin, member = await make_user(), await make_user(), await make_user()
    space = await svc.create_space(session, owner, "Dev")
    co = await ctx(session, owner, space)
    await svc.accept_invite(session, admin, (await svc.create_invite(session, co, Role.admin)).code)
    await svc.accept_invite(session, member, (await svc.create_invite(session, co, Role.member)).code)
    ca = await ctx(session, admin, space)
    with pytest.raises(Forbidden):
        await svc.set_role(session, ca, member.id, Role.viewer)
    await svc.set_role(session, co, member.id, Role.viewer)
    with pytest.raises(Forbidden):
        await svc.set_role(session, co, owner.id, Role.member)
    with pytest.raises(Forbidden):
        await svc.remove_member(session, ca, owner.id)
    await svc.remove_member(session, ca, member.id)
    assert await svc.get_membership(session, space.id, member.id) is None
    with pytest.raises(NotFound):
        await ctx(session, member, space)


async def test_delete_and_leave(session, make_user):
    owner, guest = await make_user(), await make_user()
    space = await svc.create_space(session, owner, "Tmp")
    co = await ctx(session, owner, space)
    await svc.accept_invite(session, guest, (await svc.create_invite(session, co)).code)
    await task_svc.create_task(session, co, "x")
    with pytest.raises(Invalid):
        await svc.leave_space(session, co)
    cg = await ctx(session, guest, space)
    with pytest.raises(Forbidden):
        await svc.delete_space(session, cg)
    await svc.leave_space(session, cg)
    assert (await svc.active_space(session, guest)).type == SpaceType.personal
    await svc.delete_space(session, co)
    assert (await svc.active_space(session, owner)).type == SpaceType.personal
    personal_ctx = await ctx(session, owner, await svc.active_space(session, owner))
    with pytest.raises(Invalid):
        await svc.delete_space(session, personal_ctx)


async def test_group_link(session, make_user):
    a, b = await make_user(), await make_user()
    sa, sb = await svc.create_space(session, a, "A"), await svc.create_space(session, b, "B")
    await svc.link_group(session, await ctx(session, a, sa), -100)
    with pytest.raises(Invalid):
        await svc.link_group(session, await ctx(session, b, sb), -100)
    with pytest.raises(NotFound):
        await svc.unlink_group(session, -100, await ctx(session, b, sb))
    assert (await svc.unlink_group(session, -100)).id == sa.id
    assert await svc.unlink_group(session, -100) is None


async def test_resolve_member(session, make_user):
    owner = await make_user("Owner")
    a1 = await make_user("Alisher Karimov", "alisher_k")
    a2 = await make_user("Alisher Usmonov", "ali_u")
    space = await svc.create_space(session, owner, "Dev")
    co = await ctx(session, owner, space)
    for u in (a1, a2):
        await svc.accept_invite(session, u, (await svc.create_invite(session, co)).code)
    with pytest.raises(Ambiguous) as exc:
        await svc.resolve_member(session, space.id, "Alisher")
    assert len(exc.value.params["options"]) == 2
    assert (await svc.resolve_member(session, space.id, "@ali_u")).id == a2.id
    assert (await svc.resolve_member(session, space.id, "alisher karimov")).id == a1.id
    assert (await svc.resolve_member(session, space.id, "Alisher Usmonov (@ali_u)")).id == a2.id
    assert (await svc.resolve_member(session, space.id, "Karimov, Alisher")).id == a1.id
    with pytest.raises(NotFound):
        await svc.resolve_member(session, space.id, "Bobur")
