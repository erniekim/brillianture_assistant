"""HTTP client for the existing LLM service (OpenAI / Ollama / custom)."""

from __future__ import annotations

import json
import logging
import os
from typing import Any, AsyncIterator

import httpx

log = logging.getLogger("pipeline.llm")


def _extract_path(obj: Any, path: str) -> Any:
    current = obj
    for part in path.split("."):
        if part == "":
            continue
        if isinstance(current, list):
            current = current[int(part)]
        elif isinstance(current, dict):
            current = current[part]
        else:
            raise KeyError(part)
    return current


_CANDIDATE_PATHS = (
    "response",
    "answer",
    "text",
    "content",
    "message.content",
    "choices.0.message.content",
    "data.response",
    "data.answer",
    "result",
)

_LANGUAGE_NAMES = {
    "ko": "Korean",
    "en": "English",
    "ja": "Japanese",
    "zh": "Chinese",
    "es": "Spanish",
    "fr": "French",
    "de": "German",
}


def _primary_lang(lang: str) -> str:
    code = (lang or "").strip().lower().replace("_", "-")
    return code.split("-", 1)[0] if code else "en"


def _as_mapping(value: Any) -> dict[str, Any]:
    if not value:
        return {}
    if isinstance(value, dict):
        return dict(value)
    try:
        return dict(vars(value))
    except TypeError:
        return {}


class LLMClient:
    def __init__(self, cfg: Any) -> None:
        self.cfg = cfg
        self._client = httpx.AsyncClient(timeout=cfg.timeout_sec)

    async def aclose(self) -> None:
        await self._client.aclose()

    def system_prompt(self, lang: str) -> str:
        code = _primary_lang(lang)
        prompts = _as_mapping(getattr(self.cfg, "system_prompts", None))
        if prompts.get(code):
            return str(prompts[code])
        legacy = getattr(self.cfg, f"system_prompt_{code}", "")
        if legacy:
            return str(legacy)
        name = _LANGUAGE_NAMES.get(code, "English")
        return (
            f"You are a friendly phone assistant. Reply naturally and concisely "
            f"in {name}. Keep answers to two or three sentences."
        )

    async def chat(
        self, messages: list[dict[str, str]], lang: str, session_id: str = ""
    ) -> str:
        if self.cfg.mode == "spending":
            segments = [
                seg["text"] async for seg in self._spending_stream(messages, lang, session_id)
            ]
            return " ".join(segments)
        payload, url = self._build_request(messages, lang)
        log.debug("llm POST %s", url)
        resp = await self._client.post(url, json=payload)
        resp.raise_for_status()
        data = resp.json()
        return self._extract_reply(data)

    async def notify_call_end(self, session_id: str) -> None:
        """Tell the Brillianture Assistant bridge a call ended (lets it send the lesson summary)."""
        if self.cfg.mode != "spending" or not session_id:
            return
        url = (os.getenv("SPENDING_API_URL") or self.cfg.url).rstrip("/")
        if url.endswith("/voice"):
            end_url = url[: -len("/voice")] + "/voice/end"
        else:
            end_url = url + "/end"
        try:
            await self._client.post(
                end_url, json={"session_id": session_id}, timeout=120.0
            )
            log.info("call-end notified for %s", session_id)
        except Exception as exc:
            log.warning("call-end notify failed for %s: %s", session_id, exc)

    async def chat_stream(
        self, messages: list[dict[str, str]], lang: str, session_id: str = ""
    ) -> AsyncIterator[dict[str, Any]]:
        """Yield speakable segments as ``{"text", "lang"?, "hangup"?}`` dicts.

        The Brillianture Assistant bridge may send several segments and may override the TTS
        language per segment (for example the English tutor mode), or suppress
        the pipeline's hangup-phrase check with ``hangup: False``.
        """
        if self.cfg.mode == "spending":
            async for segment in self._spending_stream(messages, lang, session_id):
                yield segment
            return
        yield {"text": await self.chat(messages, lang, session_id)}

    async def _spending_stream(
        self, messages: list[dict[str, str]], lang: str, session_id: str
    ) -> AsyncIterator[dict[str, Any]]:
        """Stream reply segments from the Brillianture Assistant voice bridge (NDJSON).

        The Brillianture Assistant keeps conversation history per ``session_id`` on its
        side, so only the newest user turn is sent. It answers simple requests
        directly with the LLM and streams an acknowledgement followed by the
        agent's answer for complex ones.
        """
        url = os.getenv("SPENDING_API_URL") or self.cfg.url
        text = ""
        for message in reversed(messages):
            if message.get("role") == "user" and message.get("content"):
                text = message["content"]
                break
        payload: dict[str, Any] = {"text": text, "language": lang}
        if session_id:
            payload["session_id"] = session_id
        log.debug("spending POST %s", url)
        async with self._client.stream("POST", url, json=payload) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                line = (line or "").strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    obj = {"text": line}
                segment = obj.get("text") if isinstance(obj, dict) else str(obj)
                if not segment or not segment.strip():
                    continue
                item: dict[str, Any] = {"text": segment.strip()}
                if isinstance(obj, dict):
                    if obj.get("lang"):
                        item["lang"] = obj["lang"]
                    if "stt_lang" in obj:
                        item["stt_lang"] = obj["stt_lang"]
                    if obj.get("hangup") is False:
                        item["hangup"] = False
                yield item

    # ------------------------------------------------------------------ internal

    def _build_request(
        self, messages: list[dict[str, str]], lang: str
    ) -> tuple[dict[str, Any], str]:
        mode = self.cfg.mode
        url = self.cfg.url.rstrip("/")
        model = self.cfg.model or "default"

        if mode == "openai":
            endpoint = url if url.endswith("/chat/completions") else url + "/chat/completions"
            return {"model": model, "messages": messages, "stream": False}, endpoint
        if mode == "ollama":
            endpoint = url if url.endswith("/api/chat") else url + "/api/chat"
            return {"model": model, "messages": messages, "stream": False}, endpoint

        # custom: post the raw message list; keep metadata for the server.
        return (
            {
                "model": self.cfg.model,
                "language": lang,
                "system": self.system_prompt(lang),
                "messages": messages,
                "stream": False,
            },
            self.cfg.url,
        )

    def _extract_reply(self, data: Any) -> str:
        if isinstance(data, str):
            return data
        if self.cfg.response_path:
            try:
                return str(_extract_path(data, self.cfg.response_path))
            except (KeyError, IndexError, TypeError, ValueError):
                log.warning("response_path %s not found in response", self.cfg.response_path)
        for path in _CANDIDATE_PATHS:
            try:
                value = _extract_path(data, path)
            except (KeyError, IndexError, TypeError, ValueError):
                continue
            if isinstance(value, str) and value.strip():
                return value
        raise ValueError(f"could not extract reply from LLM response: {data!r}")
