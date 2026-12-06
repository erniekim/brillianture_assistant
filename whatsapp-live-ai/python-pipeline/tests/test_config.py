import tempfile
import unittest
from pathlib import Path

import yaml

from config import load_config


class ConfigTests(unittest.TestCase):
    def test_defaults_without_file(self):
        cfg = load_config(None)
        self.assertEqual(cfg.server.port, 8765)
        self.assertEqual(cfg.audio.sample_rate, 16000)
        self.assertTrue(cfg.greeting.enabled)

    def test_file_overrides_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.yaml"
            path.write_text(
                yaml.safe_dump(
                    {
                        "server": {"port": 9000},
                        "llm": {"mode": "ollama", "url": "http://x"},
                    }
                ),
                encoding="utf-8",
            )
            cfg = load_config(path)
            self.assertEqual(cfg.server.port, 9000)
            self.assertEqual(cfg.llm.mode, "ollama")
            self.assertEqual(cfg.llm.url, "http://x")
            # untouched nested default survives
            self.assertEqual(cfg.llm.max_history_turns, 12)
            self.assertEqual(cfg.server.host, "127.0.0.1")


if __name__ == "__main__":
    unittest.main()
