"""WebSocket server that exposes the audio pipeline to the Go bridge."""

from __future__ import annotations

import asyncio
import logging
from typing import Any
from urllib.parse import parse_qs, urlparse

import numpy as np
from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed

from audio import iter_chunks
from config import load_config
from llm_client import LLMClient
from pipeline import CallSession
from protocol import (
    MSG_CALL_ENDED,
    MSG_CALL_STARTED,
    MSG_HANGUP,
    MSG_READY,
    MSG_SPEAKING_END,
    MSG_SPEAKING_START,
    SAMPLE_RATE,
    decode_ctrl,
    encode_ctrl,
)
from stt import SpeechToText
from tts import TextToSpeech

log = logging.getLogger("pipeline.server")


class AudioPipelineServer:
    def __init__(self, cfg: Any) -> None:
        self.cfg = cfg
        self.stt = SpeechToText(cfg.stt)
        self.tts = TextToSpeech(cfg.tts)
        self.llm = LLMClient(cfg.llm)
        self._conns: set[ServerConnection] = set()
        self._sessions: dict[str, CallSession] = {}
        self._bg_tasks: set[asyncio.Task] = set()
        self._sem = asyncio.Semaphore(max(1, cfg.server.max_connections))

    async def run(self) -> None:
        asyncio.create_task(asyncio.to_thread(self.stt.warmup))
        async with serve(
            self._handler,
            self.cfg.server.host,
            self.cfg.server.port,
            max_size=2 ** 20,
            # Announcements send audio one-way for minutes while the bridge is
            # busy playing it; keep pongs tolerant of scheduler hiccups.
            ping_interval=30,
            ping_timeout=60,
        ) as server:
            log.info(
                "audio pipeline listening on ws://%s:%d%s",
                self.cfg.server.host,
                self.cfg.server.port,
                self.cfg.server.path,
            )
            await server.serve_forever()

    async def aclose(self) -> None:
        await self.llm.aclose()

    # ------------------------------------------------------------------ handler

    async def _handler(self, ws: ServerConnection) -> None:
        path = ws.request.path if ws.request else ""
        query = parse_qs(urlparse(path).query)
        call_id = (query.get("call_id") or [""])[0]
        peer = (query.get("peer") or [""])[0]
        peer_pn = (query.get("peer_pn") or [""])[0]
        announce = (query.get("announce") or [""])[0]
        announce_lang = (query.get("announce_lang") or ["ko"])[0]

        if self._sem.locked():
            log.warning("max connections reached; rejecting %s", call_id or path)
            await ws.close(code=1013, reason="busy")
            return
        await self._sem.acquire()
        self._conns.add(ws)
        log.info("connection opened call_id=%s peer=%s", call_id or "?", peer or "?")

        session: CallSession | None = None
        try:
            if announce:
                # One-shot outbound announcement: wait for the text over the
                # WebSocket (too long for a URL), speak it, then hang up.
                async for message in ws:
                    if isinstance(message, bytes):
                        continue
                    try:
                        msg = decode_ctrl(message)
                    except Exception:
                        continue
                    if msg.get("type") == "announce":
                        await self._announce(
                            ws,
                            str(msg.get("text") or ""),
                            str(msg.get("lang") or announce_lang),
                        )
                        break
                return
            async for message in ws:
                if isinstance(message, bytes):
                    if session is not None:
                        await session.on_audio(message)
                    continue

                msg = decode_ctrl(message)
                if session is None:
                    if msg.get("type") == MSG_CALL_STARTED:
                        session = self._create_session(ws, msg, call_id, peer, peer_pn)
                        await session.send_ctrl(MSG_READY)
                        asyncio.ensure_future(session.send_greeting())
                    continue

                if msg.get("type") == MSG_CALL_ENDED:
                    break
                session.handle_ctrl(msg)
        except ConnectionClosed:
            pass
        except Exception:
            log.exception("connection error call_id=%s", call_id or "?")
        finally:
            if session is not None:
                call_id = session.call_id
                await session.close("disconnected")
                self._sessions.pop(call_id, None)
                task = asyncio.ensure_future(self.llm.notify_call_end(call_id))
                self._bg_tasks.add(task)
                task.add_done_callback(self._bg_tasks.discard)
            self._conns.discard(ws)
            self._sem.release()
            log.info("connection closed call_id=%s", call_id or "?")

    async def _announce(self, ws: ServerConnection, text: str, lang: str) -> None:
        """Speak a pre-written announcement (no VAD/STT/LLM) then request hangup."""
        text = text.strip()
        if not text:
            await ws.send(encode_ctrl({"type": MSG_HANGUP, "reason": "announce_done"}))
            return
        chunk_samples = SAMPLE_RATE * self.cfg.tts.chunk_ms // 1000
        # Real-time pacing: running ahead of the caller builds a backlog that the
        # bridge would have to drop, causing skips and a truncated tail.
        pace_s = self.cfg.tts.chunk_ms / 1000.0
        sent = 0
        next_progress = 5 * SAMPLE_RATE
        log.info("announce start: %d chars lang=%s", len(text), lang)
        try:
            await ws.send(encode_ctrl({"type": MSG_READY}))
            await ws.send(encode_ctrl({"type": MSG_SPEAKING_START}))
            async for chunk in self.tts.synthesize(text, lang):
                for piece in iter_chunks(chunk, chunk_samples):
                    if len(piece) == 0:
                        continue
                    await ws.send(piece.astype("<i2").tobytes())
                    sent += len(piece)
                    if sent >= next_progress:
                        log.info("announce progress %.0fs", sent / SAMPLE_RATE)
                        next_progress += 5 * SAMPLE_RATE
                    await asyncio.sleep(pace_s)
            # Pad the final partial frame so the bridge's PCM framer emits it.
            tail = (-sent) % chunk_samples
            if tail:
                await ws.send(np.zeros(tail, dtype="<i2").tobytes())
            await ws.send(encode_ctrl({"type": MSG_SPEAKING_END}))
            log.info(
                "announce sent %.1fs of audio; waiting for the bridge to drain",
                sent / SAMPLE_RATE,
            )
            # Keep the session open: the bridge drains its playback queue and then
            # hangs up (closing this socket). The timeout is a safety net only.
            try:
                await asyncio.wait_for(ws.recv(), timeout=60)
            except asyncio.TimeoutError:
                await ws.send(encode_ctrl({"type": MSG_HANGUP, "reason": "announce_done"}))
            except ConnectionClosed:
                pass
        except ConnectionClosed:
            log.warning(
                "announce connection closed after %.1fs of audio", sent / SAMPLE_RATE
            )
        except Exception:
            log.exception("announce failed after %.1fs of audio", sent / SAMPLE_RATE)

    def _create_session(
        self,
        ws: ServerConnection,
        msg: dict[str, Any],
        call_id: str,
        peer: str,
        peer_pn: str,
    ) -> CallSession:
        session = CallSession(
            ws,
            self.cfg,
            call_id=msg.get("call_id") or call_id or "unknown",
            peer=msg.get("peer") or peer,
            peer_pn=msg.get("peer_pn") or peer_pn,
            stt=self.stt,
            tts=self.tts,
            llm=self.llm,
        )
        self._sessions[session.call_id] = session
        return session


async def _amain() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="WhatsApp live-call audio pipeline")
    parser.add_argument("-config", "--config", default="config.yaml")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    cfg = load_config(args.config)
    server = AudioPipelineServer(cfg)
    try:
        await server.run()
    finally:
        await server.aclose()


def main() -> None:
    try:
        asyncio.run(_amain())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
