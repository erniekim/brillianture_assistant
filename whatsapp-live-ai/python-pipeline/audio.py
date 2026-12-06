"""Small audio DSP helpers (resampling / chunking)."""

from __future__ import annotations

from typing import Iterator

import numpy as np


def resample_pcm(pcm: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    """Resample int16 mono PCM between sample rates.

    Uses ``soxr`` when available and a linear interpolation fallback otherwise.
    """
    if src_rate == dst_rate or pcm.size == 0:
        return pcm.astype(np.int16, copy=False)
    try:
        import soxr

        f = pcm.astype(np.float32) / 32768.0
        out = soxr.resample(f, src_rate, dst_rate, quality="HQ")
        return np.clip(out * 32767.0, -32768, 32767).astype(np.int16)
    except Exception:
        return _linear_resample(pcm, src_rate, dst_rate)


def _linear_resample(pcm: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    n_out = int(round(len(pcm) * dst_rate / src_rate))
    if n_out <= 0:
        return np.zeros(0, dtype=np.int16)
    x_old = np.linspace(0.0, 1.0, num=len(pcm), endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=n_out, endpoint=False)
    resampled = np.interp(x_new, x_old, pcm.astype(np.float32))
    return np.clip(resampled, -32768, 32767).astype(np.int16)


def iter_chunks(pcm: np.ndarray, chunk_samples: int) -> Iterator[np.ndarray]:
    if chunk_samples <= 0:
        chunk_samples = len(pcm) or 1
    for start in range(0, len(pcm), chunk_samples):
        yield pcm[start:start + chunk_samples]
