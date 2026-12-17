from typing import Protocol

import httpx
from openai import AsyncOpenAI

from app.config import Settings

ELEVEN_STT_URL = "https://api.elevenlabs.io/v1/speech-to-text"


class SpeechToText(Protocol):
    async def transcribe(self, audio: bytes, filename: str = "voice.ogg") -> str: ...


class OpenAISTT:
    def __init__(self, api_key: str, model: str, base_url: str | None = None) -> None:
        self._client = AsyncOpenAI(api_key=api_key, base_url=base_url, timeout=60, max_retries=1)
        self.model = model

    async def transcribe(self, audio: bytes, filename: str = "voice.ogg") -> str:
        result = await self._client.audio.transcriptions.create(model=self.model, file=(filename, audio))
        return (result.text or "").strip()


class ElevenLabsSTT:
    def __init__(self, api_key: str, model: str) -> None:
        self.api_key = api_key
        self.model = model

    async def transcribe(self, audio: bytes, filename: str = "voice.ogg") -> str:
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.post(
                ELEVEN_STT_URL,
                headers={"xi-api-key": self.api_key},
                data={"model_id": self.model},
                files={"file": (filename, audio, "audio/ogg")},
            )
            response.raise_for_status()
            return (response.json().get("text") or "").strip()


def make_stt(settings: Settings) -> SpeechToText | None:
    eleven_key = settings.elevenlabs_api_key.get_secret_value()
    openai_key = settings.openai_api_key.get_secret_value()
    if settings.stt_provider == "elevenlabs" and eleven_key:
        return ElevenLabsSTT(eleven_key, settings.elevenlabs_stt_model)
    if openai_key:
        return OpenAISTT(openai_key, settings.openai_stt_model, settings.openai_base_url)
    if eleven_key:
        return ElevenLabsSTT(eleven_key, settings.elevenlabs_stt_model)
    return None
