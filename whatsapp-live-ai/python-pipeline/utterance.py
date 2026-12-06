"""Utterance boundary detection built on top of frame-level VAD results."""

from __future__ import annotations

from collections import deque


class UtteranceDetector:
    """Tracks speech boundaries and accumulates the frames of one utterance.

    ``process`` is fed one VAD frame at a time and returns ``"start"`` when
    speech begins and ``"complete"`` when the utterance ends (enough trailing
    silence, or the max duration was reached). Call ``take`` to fetch the frames
    and reset for the next utterance.
    """

    def __init__(
        self,
        frame_ms: int = 20,
        min_speech_ms: int = 250,
        end_silence_ms: int = 600,
        max_utterance_ms: int = 15000,
        pre_roll_ms: int = 300,
    ) -> None:
        self.frame_ms = frame_ms
        self.min_speech_ms = min_speech_ms
        self.end_silence_ms = end_silence_ms
        self.max_utterance_ms = max_utterance_ms
        self._pre_roll_max = max(0, pre_roll_ms // frame_ms)
        self.reset()

    def reset(self) -> None:
        self._preroll: deque[bytes] = deque()
        self.active = False
        self.frames: list[bytes] = []
        self.speech_ms = 0
        self.silence_ms = 0
        self.total_ms = 0
        self._done = False

    def process(self, frame: bytes, is_speech: bool) -> str | None:
        if self._done:
            return None
        if not self.active:
            self._preroll.append(frame)
            while len(self._preroll) > self._pre_roll_max:
                self._preroll.popleft()
            if is_speech:
                self.active = True
                self.frames = list(self._preroll)
                self._preroll.clear()
                self.speech_ms = self.frame_ms
                self.silence_ms = 0
                self.total_ms = len(self.frames) * self.frame_ms
                return "start"
            return None

        self.frames.append(frame)
        self.total_ms += self.frame_ms
        if is_speech:
            self.speech_ms += self.frame_ms
            self.silence_ms = 0
        else:
            self.silence_ms += self.frame_ms

        # A minimum speech duration is NOT required to close an utterance: short
        # noise bursts must not leave the detector stuck. The consumer decides
        # whether the captured speech is long enough to act on.
        if (
            self.silence_ms >= self.end_silence_ms
            or self.total_ms >= self.max_utterance_ms
        ):
            self._done = True
            return "complete"
        return None

    def take(self) -> tuple[list[bytes], int]:
        """Return (frames, speech_ms) and reset the detector."""
        frames = self.frames
        speech_ms = self.speech_ms
        self.reset()
        return frames, speech_ms
