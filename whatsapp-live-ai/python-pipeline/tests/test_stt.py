"""Tests for the multilingual STT language hint."""

from __future__ import annotations

import unittest
from types import SimpleNamespace

import numpy as np

from stt import SpeechToText


class FakeModel:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def transcribe(self, audio, **kwargs):
        self.calls.append(kwargs)
        if kwargs.get("language") == "xx":
            raise ValueError("unsupported language")
        segment = SimpleNamespace(text="こんにちは")
        return [segment], SimpleNamespace(language=kwargs.get("language") or "ja")


def make_stt(language: str = "auto") -> tuple[SpeechToText, FakeModel]:
    cfg = SimpleNamespace(
        model="tiny",
        device="cpu",
        compute_type="int8",
        language=language,
        beam_size=1,
        best_of=1,
        temperature=0.0,
        initial_prompt="",
    )
    stt = SpeechToText(cfg)
    model = FakeModel()
    stt._model = model
    return stt, model


class SttLanguageHintTests(unittest.TestCase):
    def test_hint_overrides_auto_and_is_normalized(self) -> None:
        stt, model = make_stt()
        text, detected = stt._transcribe_sync(
            np.zeros(10, dtype=np.float32), language_hint="JA-jp"
        )
        self.assertEqual(text, "こんにちは")
        self.assertEqual(detected, "ja")
        self.assertEqual(model.calls[0]["language"], "ja")

    def test_auto_without_hint_passes_none(self) -> None:
        stt, model = make_stt()
        stt._transcribe_sync(np.zeros(10, dtype=np.float32))
        self.assertIsNone(model.calls[0]["language"])

    def test_unsupported_hint_retries_with_configured_language(self) -> None:
        stt, model = make_stt(language="ko")
        text, detected = stt._transcribe_sync(
            np.zeros(10, dtype=np.float32), language_hint="xx"
        )
        self.assertEqual(text, "こんにちは")
        self.assertEqual(detected, "ko")
        self.assertEqual([c["language"] for c in model.calls], ["xx", "ko"])


if __name__ == "__main__":
    unittest.main()
