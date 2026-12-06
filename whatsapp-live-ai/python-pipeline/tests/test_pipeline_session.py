"""Tests for the per-call turn handling (no barge-in / no mid-reply cutoff)."""

from __future__ import annotations

import unittest

import numpy as np

from config import load_config
from pipeline import CallSession


class FakeWS:
    def __init__(self) -> None:
        self.sent: list[bytes] = []

    async def send(self, data: bytes) -> None:
        self.sent.append(data)


class FakeSTT:
    async def transcribe(self, audio, language_hint=None):
        return ("hello", language_hint or "en")


class FakeTTS:
    def synthesize(self, text, lang):
        async def gen():
            yield np.zeros(20, dtype="<i2")

        return gen()


class CapturingTTS:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def synthesize(self, text, lang):
        self.calls.append((text, lang))

        async def gen():
            yield np.zeros(20, dtype="<i2")

        return gen()


class FakeLLM:
    def system_prompt(self, lang):
        return "sys"

    async def chat_stream(self, messages, lang, session_id=None):
        yield "안녕하세요"


def make_session(**vad_overrides) -> CallSession:
    cfg = load_config(None)
    cfg.session.save_transcript = False
    for key, value in vad_overrides.items():
        setattr(cfg.vad, key, value)
    return CallSession(
        FakeWS(),
        cfg,
        call_id="t1",
        peer="peer",
        peer_pn="pn",
        stt=FakeSTT(),
        tts=FakeTTS(),
        llm=FakeLLM(),
    )


class BusyStateTests(unittest.TestCase):
    def test_ignores_input_while_responding(self) -> None:
        session = make_session()
        session.responding = True
        seen: list = []
        session.detector.process = lambda frame, is_speech: seen.append("process") or "complete"
        session.detector.take = lambda: ([b"x"], 500)
        session._schedule_turn = lambda frames: seen.append("turn")

        session._on_frame(b"\x00" * session.frame_bytes, True)

        self.assertEqual(seen, [])

    def test_barge_in_disabled_never_interrupts(self) -> None:
        session = make_session(barge_in=False)
        session.responding = True
        interrupted: list = []
        session.interrupt = lambda: interrupted.append(1)

        for _ in range(60):
            session._on_frame(b"\x00" * session.frame_bytes, True)

        self.assertEqual(interrupted, [])

    def test_barge_in_enabled_interrupts_after_threshold(self) -> None:
        session = make_session(barge_in=True, barge_in_ms=100)
        session.responding = True
        interrupted: list = []
        session.interrupt = lambda: interrupted.append(1)

        frames = 100 // session.frame_ms
        for _ in range(frames):
            session._on_frame(b"\x00" * session.frame_bytes, True)

        self.assertEqual(interrupted, [1])

    def test_schedules_turn_when_idle(self) -> None:
        session = make_session()
        session.responding = False
        session.detector.process = lambda frame, is_speech: "complete"
        session.detector.take = lambda: ([b"\x00" * session.frame_bytes] * 20, 400)
        scheduled: list = []
        session._schedule_turn = lambda frames: scheduled.append(frames)

        session._on_frame(b"\x00" * session.frame_bytes, True)

        self.assertEqual(len(scheduled), 1)


class TurnLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_interrupt_clears_busy_state(self) -> None:
        session = make_session()
        session.responding = True
        session.assistant_speaking = True

        async def _noop(*args, **kwargs):
            return None

        session.send_ctrl = _noop

        session.interrupt()

        self.assertFalse(session.responding)
        self.assertFalse(session.assistant_speaking)

    async def test_turn_clears_responding_when_done(self) -> None:
        session = make_session()
        session.responding = True
        seq = session.generation

        await session._run_turn([b"\x00\x00" * 10], seq)

        self.assertFalse(session.responding)
        self.assertFalse(session.assistant_speaking)

    async def test_superseded_turn_does_not_clear_busy(self) -> None:
        session = make_session()
        session.responding = True
        seq = session.generation
        session.generation += 1  # a newer turn took over

        await session._run_turn([b"\x00\x00" * 10], seq)

        self.assertTrue(session.responding)


class LanguageNormalizationTests(unittest.TestCase):
    def test_preserves_multilingual_codes(self) -> None:
        session = make_session()
        self.assertEqual(session._normalize_lang("ja-JP"), "ja")
        self.assertEqual(session._normalize_lang("zh_CN"), "zh")
        self.assertEqual(session._normalize_lang("ES"), "es")
        self.assertEqual(session._normalize_lang("fr"), "fr")
        self.assertEqual(session._normalize_lang("de-DE"), "de")

    def test_auto_and_empty_use_greeting_language(self) -> None:
        session = make_session()
        self.assertEqual(session._normalize_lang("auto"), session.cfg.greeting.lang)
        self.assertEqual(session._normalize_lang(""), session.cfg.greeting.lang)


class MultilingualRepliesTests(unittest.IsolatedAsyncioTestCase):
    def test_error_reply_uses_language(self) -> None:
        session = make_session()
        self.assertIn("お答えできません", session._error_reply("ja-JP"))
        self.assertEqual(
            session._error_reply("xx"),
            "Sorry, I can't answer right now. Please try again in a moment.",
        )

    async def test_greeting_uses_configured_language(self) -> None:
        session = make_session()
        tts = CapturingTTS()
        session.tts = tts
        session.cfg.greeting.lang = "ja"

        await session.send_greeting()

        self.assertEqual(tts.calls[0][1], "ja")
        self.assertIn("こんにちは", tts.calls[0][0])


class RecordingSTT:
    def __init__(self) -> None:
        self.hints: list[str | None] = []

    async def transcribe(self, audio, language_hint=None):
        self.hints.append(language_hint)
        return ("hola", language_hint or "en")


class SegmentLLM:
    def __init__(self, segment) -> None:
        self.segment = segment

    def system_prompt(self, lang):
        return "sys"

    async def chat_stream(self, messages, lang, session_id=None):
        yield self.segment


class SttHintTests(unittest.IsolatedAsyncioTestCase):
    async def test_hint_set_and_cleared_from_segments(self) -> None:
        session = make_session()
        stt = RecordingSTT()
        session.stt = stt
        session.llm = SegmentLLM(
            {"text": "こんにちは", "lang": "ja", "stt_lang": "ja"}
        )

        await session._run_turn([b"\x00\x00" * 10], session.generation)
        self.assertEqual(session.listen_lang, "ja")

        session.llm = SegmentLLM({"text": "bye", "lang": "ja", "stt_lang": ""})
        await session._run_turn([b"\x00\x00" * 10], session.generation)
        self.assertIsNone(session.listen_lang)
        self.assertEqual(stt.hints, [None, "ja"])


if __name__ == "__main__":
    unittest.main()
