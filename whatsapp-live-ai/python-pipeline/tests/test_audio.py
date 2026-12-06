import unittest
from types import SimpleNamespace

import numpy as np

from audio import iter_chunks, resample_pcm
from protocol import float32_to_pcm_bytes, pcm_bytes_to_float32


class AudioTests(unittest.TestCase):
    def test_pcm_round_trip(self):
        samples = np.array([0.0, 0.5, -0.5, 1.0, -1.0], dtype=np.float32)
        encoded = float32_to_pcm_bytes(samples)
        decoded = pcm_bytes_to_float32(encoded)
        self.assertEqual(decoded.shape, samples.shape)
        self.assertTrue(np.allclose(decoded, samples, atol=1e-3))

    def test_resample_length(self):
        pcm = (np.sin(np.linspace(0, 10, 22050)) * 1000).astype(np.int16)
        out = resample_pcm(pcm, 22050, 16000)
        self.assertEqual(out.dtype, np.int16)
        self.assertAlmostEqual(len(out), 16000, delta=2)

    def test_resample_noop(self):
        pcm = np.arange(100, dtype=np.int16)
        out = resample_pcm(pcm, 16000, 16000)
        self.assertTrue(np.array_equal(out, pcm))

    def test_iter_chunks(self):
        pcm = np.arange(10, dtype=np.int16)
        chunks = list(iter_chunks(pcm, 4))
        self.assertEqual([len(c) for c in chunks], [4, 4, 2])
        self.assertTrue(np.array_equal(np.concatenate(chunks), pcm))


if __name__ == "__main__":
    unittest.main()
