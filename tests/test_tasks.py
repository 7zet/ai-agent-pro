from datetime import UTC, datetime, timedelta

import pytest

from app.db.models import Priority, Role, TaskStatus
from app.services import tasks as svc
from app.services import timeutil
from app.services.errors import Forbidden, Invalid, NotFound
from app.services.events import drain
from app.services.spaces import active_space
from tests.helpers import ctx, team


async def test_create_and_list(session, make_user):
    u = await make_user("Ali")
    c = await ctx(session, u, await active_space(session, u))
    due = timeutil.now_utc() + timedelta(hours=2)
    task = await svc.create_task(session, c, "Hisobot", due_at=due, priority=Priority.high)
    assert task.assignee_id == u.id
    tasks, total = await svc.list_tasks(session, c, svc.TaskFilter(view="open"))
    assert total == 1 and tasks[0].id == task.id
    tasks, total = await svc.list_tasks(session, c, svc.TaskFilter(view="open", search="hisob"))
    assert total == 1
    tasks, total = await svc.list_tasks(session, c, svc.TaskFilter(view="overdue"))
    assert total == 0
    assert [e.kind for e in drain(session)] == ["task_created"]


async def test_empty_title_rejected(session, make_user):
    u = await make_user()
    space = await team(session, u)
    with pytest.raises(Invalid):
        await svc.create_task(session, await ctx(session, u, space), "   ")


async def test_space_isolation(session, make_user):
    a, b = await make_user("A"), await make_user("B")
    sa, sb = await team(session, a, name="A"), await team(session, b, name="B")
    ca, cb = await ctx(session, a, sa), await ctx(session, b, sb)
    ta = await svc.create_task(session, ca, "secret")
    await svc.create_task(session, cb, "other")

    with pytest.raises(NotFound):
        await svc.get_task(session, cb, ta.id)
    with pytest.raises(NotFound):
        await svc.update_task(session, cb, ta.id, title="hack")
    with pytest.raises(NotFound):
        await svc.delete_task(session, cb, ta.id)
    with pytest.raises(NotFound):
        await svc.complete_task(session, cb, ta.id)
    tasks, total = await svc.list_tasks(session, cb, svc.TaskFilter(view="all"))
    assert total == 1 and all(t.space_id == sb.id for t in tasks)


async def test_not_a_member_cannot_get_context(session, make_user):
    a, b = await make_user(), await make_user()
    space = await team(session, a)
    with pytest.raises(NotFound):
        await ctx(session, b, space)


async def test_roles(session, make_user):
    owner, admin, member, other, viewer = [await make_user(n) for n in "OAMXV"]
    space = await team(
        session,
        owner,
        (admin, Role.admin),
        (member, Role.member),
        (other, Role.member),
        (viewer, Role.viewer),
    )
    co, ca, cm, cx, cv = [await ctx(session, u, space) for u in (owner, admin, member, other, viewer)]

    with pytest.raises(Forbidden):
        await svc.create_task(session, cv, "nope")
    tasks, _ = await svc.list_tasks(session, cv)
    assert tasks == []

    t = await svc.create_task(session, cm, "member task", assignee_id=other.id)
    await svc.update_task(session, cx, t.id, title="assignee edits")
    owners_task = await svc.create_task(session, co, "owner task")
    with pytest.raises(Forbidden):
        await svc.update_task(session, cm, owners_task.id, title="x")
    with pytest.raises(Forbidden):
        await svc.delete_task(session, cx, t.id)
    await svc.update_task(session, ca, owners_task.id, title="admin edits")
    await svc.delete_task(session, ca, t.id)

    outsider = await make_user("Out")
    with pytest.raises(Invalid):
        await svc.create_task(session, co, "x", assignee_id=outsider.id)


async def test_complete_cancels_reminders(session, make_user):
    u = await make_user()
    space = await team(session, u)
    c = await ctx(session, u, space)
    due = timeutil.now_utc() + timedelta(days=1)
    task = await svc.create_task(session, c, "x", due_at=due)
    await svc.add_reminder(session, c, task.id, due - timedelta(hours=1))
    assert len(await svc.task_reminders(session, c, task.id)) == 1
    done, nxt = await svc.complete_task(session, c, task.id)
    assert done.status == TaskStatus.done and nxt is None
    assert await svc.task_reminders(session, c, task.id) == []


async def test_reminder_in_past_rejected(session, make_user):
    u = await make_user()
    space = await team(session, u)
    c = await ctx(session, u, space)
    task = await svc.create_task(session, c, "x")
    with pytest.raises(Invalid):
        await svc.add_reminder(session, c, task.id, timeutil.now_utc() - timedelta(hours=1))


async def test_recurrence_spawns_next(session, make_user):
    u = await make_user()
    space = await team(session, u)
    c = await ctx(session, u, space)
    due = timeutil.now_utc().replace(microsecond=0) + timedelta(hours=1)
    task = await svc.create_task(session, c, "standup", due_at=due, recurrence="FREQ=DAILY")
    await svc.add_reminder(session, c, task.id, due - timedelta(minutes=10))
    _, nxt = await svc.complete_task(session, c, task.id)
    assert nxt is not None
    assert nxt.due_at == due + timedelta(days=1)
    rems = await svc.task_reminders(session, c, nxt.id)
    assert [r.remind_at for r in rems] == [nxt.due_at - timedelta(minutes=10)]


async def test_bad_rrule(session, make_user):
    u = await make_user()
    space = await team(session, u)
    c = await ctx(session, u, space)
    with pytest.raises(Invalid):
        await svc.create_task(session, c, "x", due_at=timeutil.now_utc(), recurrence="FREQ=SOMETIMES")


async def test_due_change_shifts_reminders(session, make_user):
    u = await make_user()
    space = await team(session, u)
    c = await ctx(session, u, space)
    due = timeutil.now_utc() + timedelta(days=1)
    task = await svc.create_task(session, c, "x", due_at=due)
    await svc.add_reminder(session, c, task.id, due - timedelta(hours=1))
    await svc.update_task(session, c, task.id, due_at=due + timedelta(days=2))
    rems = await svc.task_reminders(session, c, task.id)
    assert rems[0].remind_at == due + timedelta(days=2) - timedelta(hours=1)


async def test_assign_moves_reminders(session, make_user):
    a, b = await make_user(), await make_user()
    space = await team(session, a, (b, Role.member))
    c = await ctx(session, a, space)
    task = await svc.create_task(session, c, "x", due_at=datetime.now(UTC) + timedelta(days=1))
    await svc.add_reminder(session, c, task.id, datetime.now(UTC) + timedelta(hours=3))
    await svc.assign_task(session, c, task.id, b.id)
    rems = await svc.task_reminders(session, c, task.id)
    assert rems[0].user_id == b.id
