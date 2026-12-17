import shutil
import subprocess

import httpx
import pytest

from app.integrations import tts as tts_module
from app.integrations.tts import ElevenLabsTTS

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


def _mp3_bytes(tmp_path) -> bytes:
    path = tmp_path / "tone.mp3"
    subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=1", str(path)], check=True
    )
    return path.read_bytes()


async def test_synthesize_converts_and_caches(tmp_path, monkeypatch):
    audio = _mp3_bytes(tmp_path)
    calls = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, content=audio)

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        tts_module.httpx, "AsyncClient", lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw)
    )
    tts = ElevenLabsTTS("key", "voice", "model", str(tmp_path / "cache"))
    ogg, mp3 = await tts.synthesize("Salom")
    assert ogg.exists() and ogg.stat().st_size > 0 and mp3.exists()
    assert ogg.read_bytes()[:4] == b"OggS"
    await tts.synthesize("Salom")
    assert len(calls) == 1
    assert calls[0].headers["xi-api-key"] == "key"
