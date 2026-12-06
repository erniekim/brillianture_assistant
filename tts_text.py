"""Prepare text for the language-specific TTS voices.

The shipped voices can only pronounce their own language. Anything else —
foreign scripts, currency/unit symbols, arrows, emoji — is skipped or
mispronounced. This module decides when a text needs an LLM rewrite and expands
the most common symbols deterministically.
"""

from __future__ import annotations

import os
import re

_LANGUAGE_NAMES = {
    "ko": "Korean",
    "en": "English",
    "ja": "Japanese",
    "zh": "Chinese",
    "es": "Spanish",
    "fr": "French",
    "de": "German",
}

_LATIN = r"A-Za-z\u00C0-\u024F"
_HANGUL = r"\uAC00-\uD7A3\u1100-\u11FF\u3131-\u318E"
_CJK = r"\u3400-\u4DBF\u4E00-\u9FFF"
_HIRAGANA = r"\u3040-\u309F"
_KATAKANA = r"\u30A0-\u30FF"
_PUNCT = r".,!?;:'\"()\-…·ㆍ"
_JP_PUNCT = r"、。！？「」『』・ー〜"
_CN_PUNCT = r"，。！？；：、“”‘’（）《》〈〉【】"
_EXTRA_PUNCT = r"¿¡«»…"

_SUPPORTED_RE = {
    "ko": re.compile(rf"[\s0-9{_LATIN}{_HANGUL}{_PUNCT}]+"),
    "en": re.compile(rf"[\s0-9{_LATIN}{_PUNCT}]+"),
    "ja": re.compile(
        rf"[\s0-9\uFF10-\uFF19{_LATIN}{_CJK}{_HIRAGANA}{_KATAKANA}{_PUNCT}{_JP_PUNCT}]+"
    ),
    "zh": re.compile(
        rf"[\s0-9\uFF10-\uFF19{_LATIN}{_CJK}{_PUNCT}{_CN_PUNCT}]+"
    ),
    "es": re.compile(rf"[\s0-9{_LATIN}{_PUNCT}{_EXTRA_PUNCT}]+"),
    "fr": re.compile(rf"[\s0-9{_LATIN}{_PUNCT}{_EXTRA_PUNCT}]+"),
    "de": re.compile(rf"[\s0-9{_LATIN}{_PUNCT}{_EXTRA_PUNCT}]+"),
}

# Backwards-compatible aliases.
SUPPORTED_TEXT_RE = _SUPPORTED_RE["ko"]
_EN_SUPPORTED_TEXT_RE = _SUPPORTED_RE["en"]

_NOISE_RE = re.compile(
    r"https?://|www\.|\b[\w.-]+@[\w.-]+\.\w+\b|\n"
    r"|(?:^|\n)\s*(?:[-*•]|\d+[.)])\s"
)

_PROMPT_KO = (
    "다음 답변을 전화 통화에서 음성으로 읽어 주기 좋게 다시 써 주세요. "
    "이 음성은 한국어와 영어만 지원하므로, 그 밖의 문자(중국어, 일본어, 러시아어, 아랍어 등)는 "
    "원래 의미를 살려 한국어로 옮기거나 소리 나는 대로 한글로 적으세요. "
    "한자·가나는 읽는 소리를 한글로 쓰고, 영문 약어·브랜드·인명은 한국어 TTS가 자연스럽게 읽도록 "
    "한글 음차로 적으세요(예: OpenAI→오픈에이아이, API→에이피아이). "
    "기호와 단위는 말로 풀어 쓰세요: ₩5,000→오천 원, $10→십 달러, 30%→삼십 퍼센트, "
    "25℃→이십오 도, A→B→에이에서 비, 3:2→삼 대 이, 1,000→천, 5~10→오에서 십. "
    "마크다운, 불릿, 번호 목록, 이모지, 괄호 설명, 코드, 링크, 줄바꿈은 모두 제거하세요. "
    "읽을 수 없는 문자나 기호를 남기지 말고, 설명이나 인사말 없이 정리된 문장만 출력하세요."
)

_PROMPT_EN = (
    "Rewrite the following answer so it sounds natural when read aloud on a phone call. "
    "This voice speaks English only, so translate or transliterate any non-English script "
    "(Korean, Chinese, Japanese, Cyrillic, Arabic, etc.) into how it would be pronounced in English. "
    "Spell out symbols and units: ₩5,000→five thousand won, $10→ten dollars, "
    "30%→thirty percent, 25℃→twenty-five degrees Celsius, A→B→A to B, 3:2→three to two, "
    "1,000→one thousand, 5~10→five to ten. "
    "Remove all markdown, bullets, numbering, emoji, parenthetical asides, code, links and line "
    "breaks, and turn it into natural spoken sentences. Do not leave characters the voice cannot "
    "pronounce. Output only the rewritten text, with no preamble."
)

_PROMPT_GENERIC = (
    "Rewrite the following answer so it sounds natural when read aloud on a phone call. "
    "Write it entirely in {language}. This voice speaks {language} only, so translate or "
    "transliterate any other script (Korean, Chinese, Japanese, Cyrillic, Arabic, etc.) into "
    "how it would be pronounced in {language}. Spell out currencies, percentages, "
    "temperatures, ranges, ratios and arithmetic in {language}. Remove all markdown, bullets, "
    "numbering, emoji, parenthetical asides, code, links and line breaks, and turn it into "
    "natural spoken {language} sentences. Do not leave characters the voice cannot pronounce. "
    "Output only the rewritten text, with no preamble."
)

_UNITS = {
    "ko": {
        "range": "에서",
        "percent": "퍼센트",
        "celsius": "도",
        "degree": "도",
        "to": "에서",
        "times": "곱하기",
        "divided": "나누기",
        "plus": "플러스",
        "and": "그리고",
        "won": "원",
        "dollars": "달러",
        "euros": "유로",
        "pounds": "파운드",
    },
    "en": {
        "range": "to",
        "percent": " percent",
        "celsius": " degrees Celsius",
        "degree": " degrees",
        "to": " to ",
        "times": " times ",
        "divided": " divided by ",
        "plus": " plus ",
        "and": " and ",
        "won": "won",
        "dollars": "dollars",
        "euros": "euros",
        "pounds": "pounds",
    },
    "ja": {
        "range": "から",
        "percent": "パーセント",
        "celsius": "度",
        "degree": "度",
        "to": "から",
        "times": "かける",
        "divided": "わる",
        "plus": "プラス",
        "and": "と",
        "won": "ウォン",
        "dollars": "ドル",
        "euros": "ユーロ",
        "pounds": "ポンド",
    },
    "zh": {
        "range": "到",
        "percent": "百分比",
        "celsius": "摄氏度",
        "degree": "度",
        "to": "到",
        "times": "乘以",
        "divided": "除以",
        "plus": "加",
        "and": "和",
        "won": "韩元",
        "dollars": "美元",
        "euros": "欧元",
        "pounds": "英镑",
    },
    "es": {
        "range": "a",
        "percent": " por ciento",
        "celsius": " grados Celsius",
        "degree": " grados",
        "to": " a ",
        "times": " por ",
        "divided": " dividido por ",
        "plus": " más ",
        "and": " y ",
        "won": "wones",
        "dollars": "dólares",
        "euros": "euros",
        "pounds": "libras",
    },
    "fr": {
        "range": "à",
        "percent": " pour cent",
        "celsius": " degrés Celsius",
        "degree": " degrés",
        "to": " à ",
        "times": " fois ",
        "divided": " divisé par ",
        "plus": " plus ",
        "and": " et ",
        "won": "wons",
        "dollars": "dollars",
        "euros": "euros",
        "pounds": "livres",
    },
    "de": {
        "range": "bis",
        "percent": " Prozent",
        "celsius": " Grad Celsius",
        "degree": " Grad",
        "to": " bis ",
        "times": " mal ",
        "divided": " geteilt durch ",
        "plus": " plus ",
        "and": " und ",
        "won": "Won",
        "dollars": "Dollar",
        "euros": "Euro",
        "pounds": "Pfund",
    },
}


def _primary_lang(lang: str) -> str:
    code = (lang or "").strip().lower().replace("_", "-")
    return code.split("-", 1)[0] if code else "ko"


def needs_cleanup(text: str, lang: str = "ko") -> bool:
    """True when the text contains something the selected voice can't speak."""
    text = (text or "").strip()
    if not text:
        return False
    code = _primary_lang(lang)
    pattern = _SUPPORTED_RE.get(code, _SUPPORTED_RE["en"])
    return bool(_NOISE_RE.search(text)) or not pattern.fullmatch(text)


def tts_prompt(lang: str) -> str:
    """System prompt for the TTS cleanup rewrite (env-overridable)."""
    code = _primary_lang(lang)
    if code == "ko":
        return os.getenv("VOICE_TTS_PROMPT_KO") or _PROMPT_KO
    if code == "en":
        return os.getenv("VOICE_TTS_PROMPT_EN") or _PROMPT_EN
    name = _LANGUAGE_NAMES.get(code, "English")
    override = os.getenv(f"VOICE_TTS_PROMPT_{code.upper()}")
    return override or _PROMPT_GENERIC.format(language=name)


def expand_symbols(text: str, lang: str) -> str:
    """Deterministic fallback for symbols that are unambiguous to speak."""
    if not text:
        return ""
    code = _primary_lang(lang)
    units = _UNITS.get(code, _UNITS["en"])
    no_space = code in ("ko", "ja", "zh")

    text = re.sub(
        r"(?<=[\d%℃])\s*[~∼]\s*(?=[\d₩$€£])", f" {units['range']} ", text
    )
    text = text.replace("~", " ")

    def money(pattern: str, unit: str) -> None:
        nonlocal text
        if no_space:
            text = re.sub(pattern, lambda m: f"{m.group(1)}{unit}", text)
        else:
            text = re.sub(pattern, lambda m: f"{m.group(1)} {unit}", text)

    money(r"₩\s*([\d,]+(?:\.\d+)?)", units["won"])
    money(r"\$\s*([\d,]+(?:\.\d+)?)", units["dollars"])
    money(r"€\s*([\d,]+(?:\.\d+)?)", units["euros"])
    money(r"£\s*([\d,]+(?:\.\d+)?)", units["pounds"])

    if code == "zh":
        text = re.sub(
            r"(\d+(?:[.,]\d+)?)\s*%",
            lambda m: f"百分之{m.group(1)}",
            text,
        )
        text = text.replace("%", units["percent"])
    else:
        text = text.replace("%", units["percent"])
    text = re.sub(r"℃|°C", units["celsius"], text)
    text = text.replace("°", units["degree"])
    text = re.sub(r"\s*(?:→|->)\s*", f" {units['to']} ", text)
    text = text.replace("×", f" {units['times']} ")
    text = text.replace("÷", f" {units['divided']} ")
    text = text.replace("+", f" {units['plus']} ")
    text = text.replace("&", f" {units['and']} ")
    return re.sub(r"[ \t]+", " ", text).strip()
