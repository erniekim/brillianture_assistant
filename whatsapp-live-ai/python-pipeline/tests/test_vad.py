import unittest

import numpy as np

from protocol import float32_to_pcm_bytes
from vad import VAD

FRAME_SAMPLES = 320


def silence_frame() -> bytes:
    return b"\x00\x00" * FRAME_SAMPLES


def tone_frame(amplitude: float = 0.5) -> bytes:
    t = np.arange(FRAME_SAMPLES, dtype=np.float32)
    wave = amplitude * np.sin(2 * np.pi * 440 * t / 16000.0)
    return float32_to_pcm_bytes(wave)


class VADTests(unittest.TestCase):
    def test_energy_detects_tone(self):
        vad = VAD(backend="energy", energy_threshold=0.015)
        self.assertFalse(vad.is_speech(silence_frame()))
        self.assertTrue(vad.is_speech(tone_frame()))

    def test_frame_size_validation(self):
        vad = VAD(backend="energy")
        with self.assertRaises(ValueError):
            vad.is_speech(b"\x00\x00")


if __name__ == "__main__":
    unittest.main()
