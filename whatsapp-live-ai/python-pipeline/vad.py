"""Voice activity detection with a webrtcvad backend and an energy fallback."""

from __future__ import annotations

import numpy as np

try:  # pragma: no cover - import availability depends on the environment
    import webrtcvad as _webrtcvad
except Exception:  # pragma: no cover
    _webrtcvad = None


class VAD:
    """Frame-level speech detector.

    ``is_speech`` takes raw little-endian int16 mono frames whose length must be
    one of 10/20/30 ms at the configured sample rate (webrtcvad requirement).
    """

    def __init__(
        self,
        backend: str = "webrtcvad",
        aggressiveness: int = 2,
        energy_threshold: float = 0.015,
        sample_rate: int = 16000,
        frame_ms: int = 20,
    ) -> None:
        self.sample_rate = sample_rate
        self.frame_ms = frame_ms
        self.frame_samples = sample_rate * frame_ms // 1000
        self.frame_bytes = self.frame_samples * 2
        self.energy_threshold = energy_threshold

        self._backend = "energy"
        self._vad = None
        if backend == "webrtcvad" and _webrtcvad is not None:
            self._vad = _webrtcvad.Vad(max(0, min(3, int(aggressiveness))))
            self._backend = "webrtcvad"

    @property
    def backend(self) -> str:
        return self._backend

    @property
    def frame_duration_ms(self) -> int:
        return self.frame_ms

    def is_speech(self, frame: bytes) -> bool:
        if len(frame) != self.frame_bytes:
            raise ValueError(
                f"expected {self.frame_bytes} bytes, got {len(frame)}"
            )
        if self._vad is not None:
            return self._vad.is_speech(frame, self.sample_rate)
        return self._energy_is_speech(frame)

    def _energy_is_speech(self, frame: bytes) -> bool:
        samples = np.frombuffer(frame, dtype="<i2").astype(np.float32) / 32768.0
        if samples.size == 0:
            return False
        rms = float(np.sqrt(np.mean(samples * samples)))
        return rms >= self.energy_threshold
