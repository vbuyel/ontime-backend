# Speech adapters: local Whisper loaded once per process, remote edge-tts (checked 2026-10-20).
# faster-whisper 1.2.1 (github.com/SYSTRAN/faster-whisper): WhisperModel(size, device, compute_type); transcribe(path |
#   BinaryIO | ndarray, language=...) → (lazy segments generator, info). Input is decoded by PyAV, so the browser's
#   webm/opus works as is. It passes `metadata_errors` to av.open, which av 19 removed → av is pinned to 18.
# edge-tts 7.3.1 (github.com/rany2/edge-tts, LGPLv3): Communicate(text, voice).stream() async-yields chunks
#   {"type": "audio", "data": bytes} (24 kHz 48 kbps mono mp3) and boundary metadata. Russian voices:
#   ru-RU-SvetlanaNeural, ru-RU-DmitryNeural. It calls Microsoft Edge's undocumented Read Aloud service: no SLA, and
#   server use is not covered by Microsoft's terms (non-commercial only). Use Azure AI Speech before taking payments.
import asyncio
import io
import re

import edge_tts
from faster_whisper import WhisperModel

from app.domain.ports import SpeechToText, TextToSpeech

VOICE = "ru-RU-SvetlanaNeural"
LINK = re.compile(r"https?://\S+")  # shown in the transcript; spelled out aloud it is noise


class WhisperSTT(SpeechToText):
    def __init__(self, model: str) -> None:
        self.model = WhisperModel(model, device="cpu", compute_type="int8")

    def transcribe(self, audio: bytes) -> str:
        segments, _ = self.model.transcribe(io.BytesIO(audio), language="ru", vad_filter=True)
        return "".join(segment.text for segment in segments).strip()


class EdgeTTS(TextToSpeech):
    def synthesize(self, text: str) -> bytes:
        return asyncio.run(self._synthesize(LINK.sub("", text)))  # runs in a worker thread, which has no event loop

    @staticmethod
    async def _synthesize(text: str) -> bytes:
        chunks = edge_tts.Communicate(text, VOICE).stream()
        return b"".join([chunk["data"] async for chunk in chunks if chunk["type"] == "audio"])
