"""Tests for language -> TTS voice selection (multi-language tutor support)."""

from __future__ import annotations

import unittest

from config import load_config
from tts import TextToSpeech


class VoiceSelectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = load_config(None)
        self.tts = TextToSpeech(self.cfg.tts)

    def test_edge_voice_for_tutor_languages(self) -> None:
        expected = {
            "ko": "ko-KR-SunHiNeural",
            "en": "en-US-AriaNeural",
            "ja": "ja-JP-NanamiNeural",
            "zh": "zh-CN-XiaoxiaoNeural",
            "es": "es-ES-ElviraNeural",
            "fr": "fr-FR-DeniseNeural",
            "de": "de-DE-KatjaNeural",
        }
        for lang, voice in expected.items():
            self.assertEqual(self.tts.edge_voice_name(lang), voice)

    def test_edge_voice_accepts_locale_tags_and_case(self) -> None:
        self.assertEqual(self.tts.edge_voice_name("JA-jp"), "ja-JP-NanamiNeural")
        self.assertEqual(self.tts.edge_voice_name("zh_CN"), "zh-CN-XiaoxiaoNeural")

    def test_unknown_language_falls_back_to_english_edge_voice(self) -> None:
        self.assertEqual(self.tts.edge_voice_name("xx"), "en-US-AriaNeural")

    def test_piper_supports_configured_languages(self) -> None:
        for lang in ("ko", "en", "ja", "zh", "es", "fr", "de"):
            self.assertTrue(self.tts.supports_piper(lang), lang)
        self.assertFalse(self.tts.supports_piper("xx"))
        self.assertEqual(self.tts.voice_name("ja"), "ja_JP-hi_fi_captain-medium")

    def test_config_can_add_piper_voice(self) -> None:
        self.cfg.tts.piper.voices.ja = "ja_JP-test-medium"
        self.assertTrue(self.tts.supports_piper("ja"))
        self.assertEqual(self.tts.voice_name("ja-JP"), "ja_JP-test-medium")

    def test_config_can_override_edge_voice(self) -> None:
        self.cfg.tts.edge.voices.ja = "ja-JP-KeitaNeural"
        self.assertEqual(self.tts.edge_voice_name("ja"), "ja-JP-KeitaNeural")


if __name__ == "__main__":
    unittest.main()
