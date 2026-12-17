from app.config import Settings
from app.db.models import Role, SpaceType
from app.services import spaces as space_service
from app.services import users as user_service


async def test_personal_space_created(session):
    user, created = await user_service.get_or_create(session, 1, "ali", "Ali")
    assert created
    space = await space_service.active_space(session, user)
    assert space.type == SpaceType.personal
    member = await space_service.get_membership(session, space.id, user.id)
    assert member.role == Role.owner

    again, created = await user_service.get_or_create(session, 1, "ali2", "Ali V")
    assert not created
    assert again.id == user.id
    assert again.username == "ali2"


def test_allowed_users_parsing(monkeypatch):
    monkeypatch.delenv("BOT_TOKEN", raising=False)
    monkeypatch.setenv("TG_BOT_TOKEN", "1:x")
    monkeypatch.setenv("ALLOWED_USERS", "11, 22,33")
    s = Settings(_env_file=None)
    assert s.allowed_users == [11, 22, 33]
    assert s.bot_token.get_secret_value() == "1:x"
