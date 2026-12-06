"""Tests for the one-shot announcement path (outbound daily brief call)."""

from __future__ import annotations

import unittest
from types import SimpleNamespace

import numpy as np
from websockets.exceptions import ConnectionClosed

from audio_ws_server import AudioPipelineServer
from protocol import (
    MSG_HANGUP,
    MSG_READY,
    MSG_SPEAKING_END,
    MSG_SPEAKING_START,
    decode_ctrl,
)


class FakeWS:
    def __init__(self) -> None:
        self.sent: list[str | bytes] = []

    async def send(self, data) -> None:
        self.sent.append(data)

    async def recv(self):
        # The bridge closes the socket once its playback queue has drained.
        raise ConnectionClosed(None, None)


class FakeTTS:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def synthesize(self, text, lang):
        self.calls.append((text, lang))

        async def gen():
            yield np.zeros(1920, dtype="<i2")

        return gen()


def make_server() -> AudioPipelineServer:
    server = object.__new__(AudioPipelineServer)
    server.cfg = SimpleNamespace(tts=SimpleNamespace(chunk_ms=60, pace_factor=0.0))
    server.tts = FakeTTS()
    return server


class AnnounceTests(unittest.IsolatedAsyncioTestCase):
    async def test_speaks_text_then_holds_for_drain(self) -> None:
        server = make_server()
        ws = FakeWS()

        await server._announce(ws, "  오늘의 브리핑  ", "ko")

        self.assertEqual(server.tts.calls, [("오늘의 브리핑", "ko")])
        ctrl = [decode_ctrl(m) for m in ws.sent if isinstance(m, str)]
        self.assertEqual(
            [m["type"] for m in ctrl],
            [MSG_READY, MSG_SPEAKING_START, MSG_SPEAKING_END],
        )

        audio = [m for m in ws.sent if isinstance(m, bytes)]
        self.assertEqual(len(audio), 2)
        self.assertEqual(len(audio[0]), 960 * 2)

    async def test_empty_text_still_hangs_up(self) -> None:
        server = make_server()
        ws = FakeWS()

        await server._announce(ws, "   ", "en")

        self.assertEqual(server.tts.calls, [])
        self.assertEqual(
            [decode_ctrl(m) for m in ws.sent],
            [{"type": MSG_HANGUP, "reason": "announce_done"}],
        )
