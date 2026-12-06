"""Speech-to-text using faster-whisper."""

from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any

import numpy as np

log = logging.getLogger("pipeline.stt")


class SpeechToText:
    def __init__(self, cfg: Any) -> None:
        self.cfg = cfg
        self._model = None
        self._lock = threading.Lock()

    def _ensure_model(self):
        if self._model is not None:
            return self._model
        with self._lock:
            if self._model is None:
                from faster_whisper import WhisperModel

                log.info(
                    "loading whisper model=%s device=%s compute_type=%s",
                    self.cfg.model, self.cfg.device, self.cfg.compute_type,
                )
                self._model = WhisperModel(
                    self.cfg.model,
                    device=self.cfg.device,
                    compute_type=self.cfg.compute_type,
                )
        return self._model

    def warmup(self) -> None:
        """Load the model eagerly (call from a worker thread)."""
        self._ensure_model()

    async def transcribe(
        self, audio: np.ndarray, language_hint: str | None = None
    ) -> tuple[str, str]:
        return await asyncio.to_thread(self._transcribe_sync, audio, language_hint)

    def _transcribe_sync(
        self, audio: np.ndarray, language_hint: str | None = None
    ) -> tuple[str, str]:
        model = self._ensure_model()
        hint = (language_hint or "").strip().lower().split("-", 1)[0] or None
        configured = None if self.cfg.language == "auto" else self.cfg.language
        language = hint or configured
        kwargs = {
            "language": language,
            "beam_size": self.cfg.beam_size,
            "best_of": self.cfg.best_of,
            "temperature": self._temperature(),
            "vad_filter": False,
            "condition_on_previous_text": False,
            "without_timestamps": True,
            "repetition_penalty": float(getattr(self.cfg, "repetition_penalty", 1.1)),
            "no_repeat_ngram_size": int(getattr(self.cfg, "no_repeat_ngram_size", 3)),
            "no_speech_threshold": float(getattr(self.cfg, "no_speech_threshold", 0.6)),
            "log_prob_threshold": float(getattr(self.cfg, "log_prob_threshold", -1.0)),
            "compression_ratio_threshold": float(
                getattr(self.cfg, "compression_ratio_threshold", 2.4)
            ),
        }
        if self.cfg.initial_prompt:
            kwargs["initial_prompt"] = self.cfg.initial_prompt
        try:
            segments, info = model.transcribe(audio.astype(np.float32), **kwargs)
        except Exception:
            # An unsupported hint must not drop the caller's turn; retry once
            # with the configured/auto language.
            if not hint or hint == configured:
                raise
            log.warning("whisper rejected language hint %r; retrying automatically", hint)
            kwargs["language"] = configured
            segments, info = model.transcribe(audio.astype(np.float32), **kwargs)
        text = " ".join(seg.text.strip() for seg in segments).strip()
        detected = getattr(info, "language", None) or (language or "en")
        return text, detected

    def _temperature(self):
        """Temperature fallback list. A single 0.0 lets Whisper loop/hallucinate;
        use the standard fallback ladder in that case."""
        temp = self.cfg.temperature
        if isinstance(temp, (list, tuple)):
            return list(temp)
        if not temp:
            return [0.0, 0.2, 0.4, 0.6, 0.8, 1.0]
        return [float(temp)]
