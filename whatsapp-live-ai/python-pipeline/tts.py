"""Text-to-speech using Piper (primary) with an EdgeTTS fallback."""

from __future__ import annotations

import asyncio
import logging
import threading
from pathlib import Path
from typing import Any, AsyncIterator

import numpy as np

from audio import resample_pcm
from protocol import SAMPLE_RATE

log = logging.getLogger("pipeline.tts")

_SENTINEL = object()

# Edge neural voices for the languages the tutor can teach. Config can add or
# override entries through ``tts.edge.voices`` (ISO-639-1 -> voice name).
_DEFAULT_EDGE_VOICES: dict[str, str] = {
    "ko": "ko-KR-SunHiNeural",
    "en": "en-US-AriaNeural",
    "ja": "ja-JP-NanamiNeural",
    "zh": "zh-CN-XiaoxiaoNeural",
    "es": "es-ES-ElviraNeural",
    "fr": "fr-FR-DeniseNeural",
    "de": "de-DE-KatjaNeural",
}

_LEGACY_VOICES = ("ko", "en")


def primary_lang(lang: str) -> str:
    """Reduce ``ja-JP`` / ``ja_JP`` / ``JA`` to the ISO-639-1 ``ja``."""
    code = (lang or "").strip().lower().replace("_", "-")
    return code.split("-", 1)[0] if code else "en"


def _as_mapping(value: Any) -> dict[str, Any]:
    if not value:
        return {}
    if isinstance(value, dict):
        return dict(value)
    try:
        return dict(vars(value))
    except TypeError:
        return {}


class TextToSpeech:
    def __init__(self, cfg: Any) -> None:
        self.cfg = cfg
        self._voices: dict[str, Any] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ helpers

    def _piper_voices(self) -> dict[str, str]:
        mapping: dict[str, str] = {}
        for code in _LEGACY_VOICES:
            name = getattr(self.cfg.piper, f"{code}_voice", "")
            if name:
                mapping[code] = str(name)
        for code, name in _as_mapping(getattr(self.cfg.piper, "voices", None)).items():
            if name:
                mapping[primary_lang(code)] = str(name)
        return mapping

    def _edge_voices(self) -> dict[str, str]:
        mapping = dict(_DEFAULT_EDGE_VOICES)
        for code in _LEGACY_VOICES:
            name = getattr(self.cfg.edge, f"{code}_voice", "")
            if name:
                mapping[code] = str(name)
        for code, name in _as_mapping(getattr(self.cfg.edge, "voices", None)).items():
            if name:
                mapping[primary_lang(code)] = str(name)
        return mapping

    def supports_piper(self, lang: str) -> bool:
        """True when an offline Piper voice is configured for ``lang``."""
        return primary_lang(lang) in self._piper_voices()

    def voice_name(self, lang: str) -> str:
        voices = self._piper_voices()
        return voices.get(primary_lang(lang)) or voices.get("en", "en_US-lessac-medium")

    def edge_voice_name(self, lang: str) -> str:
        voices = self._edge_voices()
        return voices.get(primary_lang(lang)) or voices["en"]

    def _ensure_piper_voice(self, lang: str) -> Any:
        name = self.voice_name(lang)
        if name in self._voices:
            return self._voices[name]
        with self._lock:
            if name in self._voices:
                return self._voices[name]
            from piper import PiperVoice
            from piper.download_voices import download_voice

            voices_dir = Path(self.cfg.voices_dir)
            voices_dir.mkdir(parents=True, exist_ok=True)
            model_path = voices_dir / f"{name}.onnx"
            if not model_path.exists():
                log.info("downloading piper voice %s to %s", name, voices_dir)
                download_voice(name, voices_dir)
            log.info("loading piper voice %s", model_path)
            voice = PiperVoice.load(str(model_path))
            self._voices[name] = voice
            return voice

    # ------------------------------------------------------------------ public

    async def synthesize(self, text: str, lang: str) -> AsyncIterator[np.ndarray]:
        """Yield int16 mono PCM at 16 kHz for ``text``."""
        text = (text or "").strip()
        if not text:
            return
        if self.cfg.provider == "piper":
            if not self.supports_piper(lang):
                # No offline voice for this language yet: go straight to the
                # matching Edge voice instead of reading it with the English one.
                log.info(
                    "no piper voice for %s; using EdgeTTS voice %s",
                    primary_lang(lang),
                    self.edge_voice_name(lang),
                )
            else:
                try:
                    async for chunk in self._piper_stream(text, lang):
                        yield chunk
                    return
                except Exception as exc:  # pragma: no cover - depends on environment
                    if not self.cfg.fallback_to_edge:
                        raise
                    log.warning("piper synthesis failed (%s); falling back to EdgeTTS", exc)
        async for chunk in self._edge_stream(text, lang):
            yield chunk

    # ------------------------------------------------------------------- piper

    async def _piper_stream(self, text: str, lang: str) -> AsyncIterator[np.ndarray]:
        from piper import SynthesisConfig

        loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue()
        stop = threading.Event()
        syn_config = SynthesisConfig(length_scale=self.cfg.piper.length_scale)

        def worker() -> None:
            try:
                voice = self._ensure_piper_voice(lang)
                for chunk in voice.synthesize(text, syn_config):
                    if stop.is_set():
                        break
                    pcm = resample_pcm(
                        chunk.audio_int16_array, chunk.sample_rate, SAMPLE_RATE
                    )
                    loop.call_soon_threadsafe(queue.put_nowait, pcm)
            except Exception as exc:  # propagate to the consumer
                loop.call_soon_threadsafe(queue.put_nowait, exc)
            finally:
                loop.call_soon_threadsafe(queue.put_nowait, _SENTINEL)

        thread = threading.Thread(target=worker, name="piper-tts", daemon=True)
        thread.start()
        try:
            while True:
                item = await queue.get()
                if item is _SENTINEL:
                    break
                if isinstance(item, Exception):
                    raise item
                yield item
        finally:
            stop.set()

    # -------------------------------------------------------------------- edge

    async def _edge_stream(self, text: str, lang: str) -> AsyncIterator[np.ndarray]:
        import edge_tts

        communicate = edge_tts.Communicate(text, self.edge_voice_name(lang))
        mp3 = bytearray()
        async for event in communicate.stream():
            if event.get("type") == "audio":
                mp3.extend(event["data"])
        if not mp3:
            return
        pcm = await self._decode_mp3(bytes(mp3))
        if pcm.size:
            yield pcm

    async def _decode_mp3(self, data: bytes) -> np.ndarray:
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            "pipe:0",
            "-f",
            "s16le",
            "-ac",
            "1",
            "-ar",
            str(SAMPLE_RATE),
            "pipe:1",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out, err = await proc.communicate(data)
        if proc.returncode != 0:
            raise RuntimeError(f"ffmpeg decode failed: {err.decode(errors='replace')}")
        return np.frombuffer(out, dtype="<i2").copy()
