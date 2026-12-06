"""Per-call orchestration: VAD → STT → LLM → TTS with barge-in support."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Any

import numpy as np

from audio import iter_chunks
from llm_client import LLMClient
from protocol import (
    MSG_FLUSH,
    MSG_HANGUP,
    MSG_SPEAKING_END,
    MSG_SPEAKING_START,
    SAMPLE_RATE,
    decode_ctrl,
    encode_ctrl,
    pcm_bytes_to_float32,
)
from stt import SpeechToText
from tts import TextToSpeech
from utterance import UtteranceDetector
from vad import VAD

log = logging.getLogger("pipeline.session")

_ERROR_REPLIES = {
    "ko": "죄송합니다. 지금은 답변을 드리기 어렵습니다. 잠시 후 다시 시도해 주세요.",
    "en": "Sorry, I can't answer right now. Please try again in a moment.",
    "ja": "申し訳ありません。今はお答えできません。少ししてからもう一度お試しください。",
    "zh": "抱歉，我现在无法回答。请稍后再试。",
    "es": "Lo siento, ahora no puedo responder. Inténtalo de nuevo en un momento.",
    "fr": "Désolé, je ne peux pas répondre pour le moment. Veuillez réessayer dans un instant.",
    "de": "Entschuldigung, ich kann gerade nicht antworten. Bitte versuchen Sie es gleich noch einmal.",
}


def _as_mapping(value: Any) -> dict[str, Any]:
    if not value:
        return {}
    if isinstance(value, dict):
        return dict(value)
    try:
        return dict(vars(value))
    except TypeError:
        return {}


class CallSession:
    def __init__(
        self,
        ws: Any,
        cfg: Any,
        *,
        call_id: str,
        peer: str,
        peer_pn: str,
        stt: SpeechToText,
        tts: TextToSpeech,
        llm: LLMClient,
    ) -> None:
        self.ws = ws
        self.cfg = cfg
        self.call_id = call_id
        self.peer = peer
        self.peer_pn = peer_pn
        self.stt = stt
        self.tts = tts
        self.llm = llm

        self.sample_rate = SAMPLE_RATE
        self.frame_ms = cfg.audio.frame_ms
        self.frame_samples = self.sample_rate * self.frame_ms // 1000
        self.frame_bytes = self.frame_samples * 2
        self._inbuf = bytearray()

        self.vad = VAD(
            backend=cfg.vad.backend,
            aggressiveness=cfg.vad.aggressiveness,
            energy_threshold=cfg.vad.energy_threshold,
            sample_rate=self.sample_rate,
            frame_ms=self.frame_ms,
        )
        self.detector = UtteranceDetector(
            frame_ms=self.frame_ms,
            min_speech_ms=cfg.vad.min_speech_ms,
            end_silence_ms=cfg.vad.end_silence_ms,
            max_utterance_ms=cfg.vad.max_utterance_ms,
            pre_roll_ms=cfg.vad.pre_roll_ms,
        )

        self.generation = 0
        self.turn_task: asyncio.Task | None = None
        self.assistant_speaking = False
        self.responding = False
        # Language the tutor is currently practising; the Spending bridge sends
        # it per segment so short utterances are transcribed in the right language.
        self.listen_lang: str | None = None
        self.barge_ms = 0
        self.barge_enabled = bool(getattr(cfg.vad, "barge_in", False)) and cfg.vad.barge_in_ms > 0
        self.history: list[dict[str, str]] = []
        self.closed = False
        self._send_lock = asyncio.Lock()
        self.started_at = time.time()
        self._log_dir = Path(cfg.session.log_dir)
        if cfg.session.save_transcript:
            self._log_dir.mkdir(parents=True, exist_ok=True)

    # --------------------------------------------------------------- feed audio

    async def on_audio(self, data: bytes) -> None:
        if self.closed:
            return
        self._inbuf.extend(data)
        while len(self._inbuf) >= self.frame_bytes:
            frame = bytes(self._inbuf[: self.frame_bytes])
            del self._inbuf[: self.frame_bytes]
            is_speech = self.vad.is_speech(frame)
            self._on_frame(frame, is_speech)

    def _on_frame(self, frame: bytes, is_speech: bool) -> None:
        # While the assistant is handling/answering a turn, ignore further caller
        # audio so a stray noise or backchannel cannot cut the reply off. The
        # caller is heard again once the whole turn (STT → LLM → TTS) is finished.
        if self.responding:
            if self.barge_enabled:
                self.barge_ms = self.barge_ms + self.frame_ms if is_speech else 0
                if self.barge_ms >= self.cfg.vad.barge_in_ms:
                    log.info("barge-in detected on %s", self.call_id)
                    self.interrupt()
            return

        event = self.detector.process(frame, is_speech)
        if event == "complete":
            frames, speech_ms = self.detector.take()
            if speech_ms >= self.cfg.vad.min_speech_ms:
                self._schedule_turn(frames)

    def interrupt(self) -> None:
        self.generation += 1
        if self.turn_task and not self.turn_task.done():
            self.turn_task.cancel()
        self.turn_task = None
        self.assistant_speaking = False
        self.responding = False
        self.barge_ms = 0
        self.detector.reset()
        asyncio.ensure_future(self.send_ctrl(MSG_FLUSH))

    # ------------------------------------------------------------------- turns

    def _schedule_turn(self, frames: list[bytes]) -> None:
        self.generation += 1
        seq = self.generation
        if self.turn_task and not self.turn_task.done():
            self.turn_task.cancel()
        self.responding = True
        self.barge_ms = 0
        self.turn_task = asyncio.ensure_future(self._run_turn(frames, seq))

    async def _run_turn(self, frames: list[bytes], seq: int) -> None:
        try:
            audio = pcm_bytes_to_float32(b"".join(frames))
            if audio.size == 0:
                return
            text, lang = await self.stt.transcribe(
                audio, language_hint=self.listen_lang
            )
            if seq != self.generation or self.closed:
                return
            text = (text or "").strip()
            if not text:
                return
            lang = self._normalize_lang(lang)
            log.info("[%s] user(%s): %s", self.call_id, lang, text)
            self._transcript("user", text, lang)
            self.history.append({"role": "user", "content": text})

            streamed = False
            suppress_hangup = False
            last_segment = ""
            try:
                async for segment in self.llm.chat_stream(
                    self._messages(lang), lang, session_id=self.call_id
                ):
                    if isinstance(segment, dict):
                        segment_text = (segment.get("text") or "").strip()
                        segment_lang = self._normalize_lang(segment.get("lang") or lang)
                        if "stt_lang" in segment:
                            hint = (segment.get("stt_lang") or "").strip()
                            self.listen_lang = (
                                self._normalize_lang(hint) if hint else None
                            )
                        if segment.get("hangup") is False:
                            suppress_hangup = True
                    else:
                        segment_text = (segment or "").strip()
                        segment_lang = lang
                    if not segment_text:
                        continue
                    if seq != self.generation or self.closed:
                        return
                    streamed = True
                    last_segment = segment_text
                    log.info(
                        "[%s] assistant(%s): %s",
                        self.call_id,
                        segment_lang,
                        segment_text,
                    )
                    self._transcript("assistant", segment_text, segment_lang)
                    self.history.append({"role": "assistant", "content": segment_text})
                    await self._speak(segment_text, segment_lang, seq)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.error("[%s] turn streaming failed: %s", self.call_id, exc)
                if not streamed and seq == self.generation and not self.closed:
                    await self._speak(self._error_reply(lang), lang, seq)
                return

            if not streamed:
                if seq == self.generation and not self.closed:
                    await self._speak(self._error_reply(lang), lang, seq)
                return

            if seq == self.generation and not suppress_hangup:
                self._maybe_hangup(last_segment)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.exception("[%s] turn failed: %s", self.call_id, exc)
        finally:
            # Only the current turn owns the busy state; a superseding turn clears it.
            if seq == self.generation:
                self.responding = False
                self.barge_ms = 0

    def _error_reply(self, lang: str) -> str:
        code = self._normalize_lang(lang)
        replies = _as_mapping(getattr(self.cfg.llm, "error_replies", None))
        if replies.get(code):
            return str(replies[code])
        legacy = getattr(self.cfg.llm, f"error_reply_{code}", "")
        if legacy:
            return str(legacy)
        return _ERROR_REPLIES.get(code) or _ERROR_REPLIES["en"]

    async def send_greeting(self) -> None:
        if not self.cfg.greeting.enabled or self.closed:
            return
        lang = self.cfg.greeting.lang
        code = self._normalize_lang(lang)
        messages = _as_mapping(getattr(self.cfg.greeting, "messages", None))
        text = messages.get(code) or (
            self.cfg.greeting.ko if code == "ko" else self.cfg.greeting.en
        )
        self.generation += 1
        seq = self.generation
        self.history.append({"role": "assistant", "content": text})
        self._transcript("assistant", text, lang)
        self.responding = True
        self.barge_ms = 0
        try:
            await self._speak(text, lang, seq)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("[%s] greeting failed", self.call_id)
        finally:
            if seq == self.generation:
                self.responding = False
                self.barge_ms = 0

    async def _speak(self, text: str, lang: str, seq: int) -> None:
        self.assistant_speaking = True
        self.barge_ms = 0
        await self.send_ctrl(MSG_SPEAKING_START)
        chunk_samples = self.sample_rate * self.cfg.tts.chunk_ms // 1000
        sleep_s = (self.cfg.tts.chunk_ms / 1000.0) * self.cfg.tts.pace_factor
        try:
            async for chunk in self.tts.synthesize(text, lang):
                if seq != self.generation or self.closed:
                    break
                first = True
                for piece in iter_chunks(chunk, chunk_samples):
                    if seq != self.generation or self.closed:
                        break
                    await self.send_binary(piece.astype("<i2").tobytes())
                    if first:
                        first = False
                        continue
                    await asyncio.sleep(sleep_s)
        finally:
            self.assistant_speaking = False
            await self.send_ctrl(MSG_SPEAKING_END)

    # ----------------------------------------------------------------- helpers

    def _normalize_lang(self, lang: str) -> str:
        code = (lang or "").strip().lower().replace("_", "-")
        if not code or code == "auto":
            return self.cfg.greeting.lang
        return code.split("-", 1)[0] or self.cfg.greeting.lang

    def _messages(self, lang: str) -> list[dict[str, str]]:
        max_msgs = max(2, self.cfg.llm.max_history_turns * 2)
        history = self.history[-max_msgs:]
        return [{"role": "system", "content": self.llm.system_prompt(lang)}, *history]

    def _maybe_hangup(self, reply: str) -> None:
        lowered = reply.lower()
        for phrase in self.cfg.hangup_phrases or []:
            if phrase and phrase.lower() in lowered:
                log.info("[%s] hangup phrase matched: %s", self.call_id, phrase)
                asyncio.ensure_future(self.send_ctrl(MSG_HANGUP, reason="phrase"))
                return

    def _transcript(self, role: str, text: str, lang: str) -> None:
        if not self.cfg.session.save_transcript:
            return
        try:
            path = self._log_dir / f"{self.call_id}.jsonl"
            with path.open("a", encoding="utf-8") as fh:
                fh.write(
                    json.dumps(
                        {
                            "ts": round(time.time(), 3),
                            "role": role,
                            "lang": lang,
                            "text": text,
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        except OSError as exc:
            log.warning("transcript write failed: %s", exc)

    async def send_binary(self, data: bytes) -> None:
        if self.closed:
            return
        async with self._send_lock:
            await self.ws.send(data)

    async def send_ctrl(self, msg_type: str, **fields: Any) -> None:
        if self.closed and msg_type != MSG_SPEAKING_END:
            return
        payload = {"type": msg_type, **fields}
        async with self._send_lock:
            await self.ws.send(encode_ctrl(payload))

    def handle_ctrl(self, msg: dict[str, Any]) -> None:
        msg_type = msg.get("type")
        if msg_type == "pong":
            return
        log.debug("[%s] control: %s", self.call_id, msg)

    async def close(self, reason: str = "") -> None:
        if self.closed:
            return
        self.closed = True
        self.generation += 1
        if self.turn_task and not self.turn_task.done():
            self.turn_task.cancel()
        log.info("[%s] session closed (%s)", self.call_id, reason)
