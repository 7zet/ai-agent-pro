import asyncio

import pytest

pytest.importorskip("pytgcalls")

from pyrogram import Client  # noqa: E402
from pytgcalls.exceptions import CallDeclined, TimedOutAnswer  # noqa: E402

from app.integrations.call_provider import ANSWERED, DECLINED, FAILED, NO_ANSWER, CallRequest  # noqa: E402
from userbot.caller import Caller  # noqa: E402


class FakeUser:
    id = 42


class FakeClient:
    async def get_users(self, target):
        if target in (42, "ali"):
            return FakeUser()
        raise ValueError(target)


class FakeCalls:
    def __init__(self, outcome=None):
        self.outcome = outcome
        self.left = []

    async def play(self, chat_id, stream, config=None):
        if self.outcome:
            raise self.outcome

    async def leave_call(self, chat_id):
        self.left.append(chat_id)


def make_caller(outcome=None):
    caller = Caller.__new__(Caller)
    caller.client = FakeClient()
    caller.calls = FakeCalls(outcome)
    caller.answer_timeout = 1
    caller.max_seconds = 1
    caller._finished = {}
    return caller


@pytest.fixture
def audio(tmp_path):
    path = tmp_path / "a.mp3"
    path.write_bytes(b"x")
    return str(path)


async def test_answered(audio):
    caller = make_caller()
    req = CallRequest(1, 42, None, audio, 1)
    task = asyncio.create_task(caller.call(req))
    await asyncio.sleep(0.05)
    caller._finished[42].set()
    result = await task
    assert result.status == ANSWERED and caller.calls.left == [42]


@pytest.mark.parametrize(("exc", "status"), [(TimedOutAnswer(), NO_ANSWER), (CallDeclined(42), DECLINED)])
async def test_not_answered(audio, exc, status):
    result = await make_caller(exc).call(CallRequest(1, 42, None, audio, 1))
    assert result.status == status


async def test_unknown_peer_and_missing_audio(audio):
    assert (await make_caller().call(CallRequest(1, 7, None, audio, 1))).detail == "peer_unknown"
    assert (await make_caller().call(CallRequest(1, 7, "ali", audio, 1))).status == ANSWERED
    assert (await make_caller().call(CallRequest(1, 42, None, "/nope.mp3", 1))).status == FAILED


async def test_caller_accepts_real_client():
    client = Client("test", api_id=1, api_hash="x", in_memory=True)
    assert Caller(client, answer_timeout=1, max_seconds=1).calls is not None
