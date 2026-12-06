"""Configuration loading for the audio pipeline."""

from __future__ import annotations

import copy
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import yaml

DEFAULTS: dict[str, Any] = {
    "server": {
        "host": "127.0.0.1",
        "port": 8765,
        "path": "/audio",
        "max_connections": 4,
    },
    "audio": {"sample_rate": 16000, "frame_ms": 20},
    "vad": {
        "backend": "webrtcvad",
        "aggressiveness": 2,
        "energy_threshold": 0.015,
        "min_speech_ms": 250,
        "end_silence_ms": 600,
        "max_utterance_ms": 15000,
        "pre_roll_ms": 300,
        "barge_in": False,
        "barge_in_ms": 200,
    },
    "stt": {
        "model": "small",
        "device": "auto",
        "compute_type": "int8",
        "language": "auto",
        "beam_size": 1,
        "best_of": 1,
        "temperature": 0.0,
        "initial_prompt": "",
        "repetition_penalty": 1.1,
        "no_repeat_ngram_size": 3,
        "no_speech_threshold": 0.6,
        "log_prob_threshold": -1.0,
        "compression_ratio_threshold": 2.4,
    },
    "tts": {
        "provider": "piper",
        "fallback_to_edge": True,
        "voices_dir": "./voices",
        "piper": {
            "ko_voice": "ko_KR-kss-medium",
            "en_voice": "en_US-lessac-medium",
            "voices": {
                "ja": "ja_JP-hi_fi_captain-medium",
                "zh": "zh_CN-huayan-medium",
                "es": "es_ES-davefx-medium",
                "fr": "fr_FR-siwis-medium",
                "de": "de_DE-thorsten-medium",
            },
            "length_scale": 1.0,
        },
        "edge": {
            "ko_voice": "ko-KR-SunHiNeural",
            "en_voice": "en-US-AriaNeural",
            "voices": {
                "ja": "ja-JP-NanamiNeural",
                "zh": "zh-CN-XiaoxiaoNeural",
                "es": "es-ES-ElviraNeural",
                "fr": "fr-FR-DeniseNeural",
                "de": "de-DE-KatjaNeural",
            },
        },
        "chunk_ms": 60,
        "pace_factor": 0.95,
    },
    "llm": {
        "mode": "custom",
        "url": "http://localhost:8000/chat",
        "model": "",
        "timeout_sec": 20.0,
        "max_history_turns": 12,
        "response_path": "",
        "system_prompt_ko": "You are a friendly phone assistant.",
        "system_prompt_en": "You are a friendly phone assistant.",
        "system_prompts": {
            "ja": "あなたは親切な電話アシスタントです。自然で簡潔な日本語で、一度に二、三文で答えてください。",
            "zh": "你是一位友好的电话助手。请用自然简洁的中文回答，每次两到三句话。",
            "es": "Eres un asistente telefónico amable. Responde de forma natural y concisa en español, en dos o tres frases.",
            "fr": "Vous êtes un assistant téléphonique aimable. Répondez naturellement et brièvement en français, en deux ou trois phrases.",
            "de": "Du bist ein freundlicher Telefonassistent. Antworte natürlich und kurz auf Deutsch, in zwei oder drei Sätzen.",
        },
        "error_reply_ko": "죄송합니다. 지금은 답변을 드리기 어렵습니다. 잠시 후 다시 시도해 주세요.",
        "error_reply_en": "Sorry, I can't answer right now. Please try again in a moment.",
        "error_replies": {
            "ja": "申し訳ありません。今はお答えできません。少ししてからもう一度お試しください。",
            "zh": "抱歉，我现在无法回答。请稍后再试。",
            "es": "Lo siento, ahora no puedo responder. Inténtalo de nuevo en un momento.",
            "fr": "Désolé, je ne peux pas répondre pour le moment. Veuillez réessayer dans un instant.",
            "de": "Entschuldigung, ich kann gerade nicht antworten. Bitte versuchen Sie es gleich noch einmal.",
        },
    },
    "greeting": {
        "enabled": True,
        "lang": "ko",
        "ko": "안녕하세요, 무엇을 도와드릴까요?",
        "en": "Hello, how can I help you?",
        "messages": {
            "ja": "こんにちは。どのようにお手伝いしましょうか？",
            "zh": "您好，我能帮您什么？",
            "es": "Hola, ¿en qué puedo ayudarte?",
            "fr": "Bonjour, comment puis-je vous aider ?",
            "de": "Hallo, wie kann ich Ihnen helfen?",
        },
    },
    "session": {
        "log_dir": "./logs",
        "save_transcript": True,
        "max_call_seconds": 1800,
    },
    "hangup_phrases": [],
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _to_namespace(value: Any) -> Any:
    if isinstance(value, dict):
        return SimpleNamespace(**{k: _to_namespace(v) for k, v in value.items()})
    if isinstance(value, list):
        return [_to_namespace(v) for v in value]
    return value


def load_config(path: str | Path | None = None) -> SimpleNamespace:
    """Load YAML config merged over the built-in defaults."""
    data: dict[str, Any] = {}
    if path is not None:
        p = Path(path)
        if p.exists():
            with p.open("r", encoding="utf-8") as fh:
                data = yaml.safe_load(fh) or {}
    return _to_namespace(_deep_merge(DEFAULTS, data))
