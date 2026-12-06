"""Wire protocol helpers shared by the pipeline components.

See ../shared/protocol.md for the full contract.
"""

from __future__ import annotations

import json
from typing import Any

import numpy as np

SAMPLE_RATE = 16000

# Go -> Python
MSG_CALL_STARTED = "call_started"
MSG_CALL_ENDED = "call_ended"
MSG_PONG = "pong"

# Python -> Go
MSG_READY = "ready"
MSG_FLUSH = "flush"
MSG_SPEAKING_START = "speaking_start"
MSG_SPEAKING_END = "speaking_end"
MSG_HANGUP = "hangup"
MSG_PING = "ping"


def pcm_bytes_to_float32(buf: bytes) -> np.ndarray:
    """Decode little-endian int16 PCM bytes to float32 in [-1, 1]."""
    if len(buf) % 2:
        buf = buf[:-1]
    if not buf:
        return np.zeros(0, dtype=np.float32)
    samples = np.frombuffer(buf, dtype="<i2")
    return (samples.astype(np.float32) / 32768.0)


def float32_to_pcm_bytes(arr: np.ndarray) -> bytes:
    """Encode float32 samples in [-1, 1] as little-endian int16 PCM bytes."""
    if arr.dtype != np.float32:
        arr = arr.astype(np.float32)
    clipped = np.clip(arr, -1.0, 1.0)
    return (clipped * 32767.0).astype("<i2").tobytes()


def encode_ctrl(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False)


def decode_ctrl(text: str) -> dict[str, Any]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}
