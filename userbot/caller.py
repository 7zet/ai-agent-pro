import asyncio
import logging
import subprocess
from pathlib import Path

from pyrogram import Client
from pyrogram.errors import PeerIdInvalid, RPCError, UsernameInvalid, UsernameNotOccupied
from pytgcalls import PyTgCalls
from pytgcalls import filters as fl
from pytgcalls.exceptions import CallBusy, CallDeclined, CallDiscarded, TimedOutAnswer
from pytgcalls.types import CallConfig, ChatUpdate, MediaStream, StreamEnded

from app.integrations.call_provider import ANSWERED, DECLINED, FAILED, NO_ANSWER, CallRequest, CallResult

log = logging.getLogger("userbot")


def audio_seconds(path: str) -> float:
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
        return float(out.stdout.strip())
    except (subprocess.SubprocessError, ValueError, FileNotFoundError):
        return 20.0


class Caller:
    def __init__(self, client: Client, answer_timeout: int, max_seconds: int) -> None:
        self.client = client
        self.calls = PyTgCalls(client)
        self.answer_timeout = answer_timeout
        self.max_seconds = max_seconds
        self._finished: dict[int, asyncio.Event] = {}
        self.calls.on_update(fl.stream_end())(self._on_stream_end)
        self.calls.on_update(fl.chat_update(ChatUpdate.Status.DISCARDED_CALL | ChatUpdate.Status.BUSY_CALL))(
            self._on_discarded
        )
        self.calls.on_update(fl.chat_update(ChatUpdate.Status.INCOMING_CALL))(self._on_incoming)

    async def start(self) -> None:
        await self.calls.start()

    async def _on_stream_end(self, _: PyTgCalls, update: StreamEnded) -> None:
        if event := self._finished.get(update.chat_id):
            event.set()

    async def _on_discarded(self, _: PyTgCalls, update: ChatUpdate) -> None:
        if event := self._finished.get(update.chat_id):
            event.set()

    async def _on_incoming(self, _: PyTgCalls, update: ChatUpdate) -> None:
        try:
            await self.calls.leave_call(update.chat_id)
        except Exception:
            log.debug("could not reject incoming call")

    async def _resolve(self, req: CallRequest) -> int | None:
        for target in (req.telegram_id, req.username):
            if not target:
                continue
            try:
                user = await self.client.get_users(target)
                return user.id
            except (PeerIdInvalid, UsernameInvalid, UsernameNotOccupied, KeyError, ValueError):
                continue
            except RPCError as exc:
                log.warning("resolve failed: %s", exc)
        return None

    async def call(self, req: CallRequest) -> CallResult:
        if not await asyncio.to_thread(Path(req.audio_path).exists):
            return CallResult(req.reminder_id, req.attempt, FAILED, "audio_missing")
        user_id = await self._resolve(req)
        if user_id is None:
            return CallResult(req.reminder_id, req.attempt, FAILED, "peer_unknown")

        finished = asyncio.Event()
        self._finished[user_id] = finished
        stream = MediaStream(req.audio_path, video_flags=MediaStream.Flags.IGNORE)
        try:
            await self.calls.play(user_id, stream, config=CallConfig(timeout=self.answer_timeout))
        except TimedOutAnswer:
            return CallResult(req.reminder_id, req.attempt, NO_ANSWER)
        except (CallDeclined, CallBusy) as exc:
            return CallResult(req.reminder_id, req.attempt, DECLINED, type(exc).__name__)
        except CallDiscarded:
            return CallResult(req.reminder_id, req.attempt, NO_ANSWER, "discarded")
        except Exception as exc:
            log.exception("call failed")
            self._finished.pop(user_id, None)
            return CallResult(req.reminder_id, req.attempt, FAILED, type(exc).__name__)

        limit = min(self.max_seconds, await asyncio.to_thread(audio_seconds, req.audio_path) + 4)
        try:
            await asyncio.wait_for(finished.wait(), timeout=limit)
        except TimeoutError:
            pass
        finally:
            self._finished.pop(user_id, None)
            try:
                await self.calls.leave_call(user_id)
            except Exception:
                log.debug("leave_call after hangup")
        return CallResult(req.reminder_id, req.attempt, ANSWERED)
