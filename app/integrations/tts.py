import asyncio
import hashlib
import logging
from pathlib import Path

import httpx

from app.config import Settings

log = logging.getLogger(__name__)
TTS_URL = "https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"


class TTSError(Exception):
    pass


async def to_ogg_opus(source: Path, target: Path) -> None:
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-y",
        "-loglevel",
        "error",
        "-i",
        str(source),
        "-c:a",
        "libopus",
        "-b:a",
        "48k",
        "-ac",
        "1",
        "-ar",
        "48000",
        str(target),
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    _, err = await proc.communicate()
    if proc.returncode != 0:
        raise TTSError(f"ffmpeg failed: {err.decode()[:200]}")


class ElevenLabsTTS:
    def __init__(self, api_key: str, voice_id: str, model: str, cache_dir: str) -> None:
        self.api_key = api_key
        self.voice_id = voice_id
        self.model = model
        self.cache = Path(cache_dir)
        self.cache.mkdir(parents=True, exist_ok=True)

    def _key(self, text: str) -> str:
        return hashlib.sha256(f"{self.voice_id}|{self.model}|{text}".encode()).hexdigest()[:32]

    async def synthesize(self, text: str) -> tuple[Path, Path]:
        key = self._key(text)
        mp3 = self.cache / f"{key}.mp3"
        ogg = self.cache / f"{key}.ogg"
        if ogg.exists() and mp3.exists():
            return ogg, mp3
        if not mp3.exists():
            async with httpx.AsyncClient(timeout=60) as client:
                response = await client.post(
                    TTS_URL.format(voice_id=self.voice_id),
                    params={"output_format": "mp3_44100_128"},
                    headers={"xi-api-key": self.api_key, "accept": "audio/mpeg"},
                    json={"text": text, "model_id": self.model},
                )
            if response.status_code != 200:
                raise TTSError(f"elevenlabs {response.status_code}")
            tmp = mp3.with_suffix(".part")
            tmp.write_bytes(response.content)
            tmp.replace(mp3)
        await to_ogg_opus(mp3, ogg)
        return ogg, mp3


def make_tts(settings: Settings) -> ElevenLabsTTS | None:
    if not settings.tts_enabled:
        return None
    return ElevenLabsTTS(
        settings.elevenlabs_api_key.get_secret_value(),
        settings.elevenlabs_voice_id,
        settings.elevenlabs_model,
        settings.audio_cache_dir,
    )
