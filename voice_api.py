"""
voice_api.py
============
Async HTTP bridge for WhatsApp live calls.

Instead of always paying the full agent cost (``handle_unified_message``), a
``nimble`` router (``/v1/systemone``) decides per utterance whether the request
is a simple chat or something that needs tools / external actions:

  * simple -> answer directly with the fast LLM (low latency)
  * complex -> speak a short acknowledgement first, then run the agent and
               speak its final answer

Responses are streamed as NDJSON so the phone pipeline can start speaking the
acknowledgement while the agent is still working. Each line is
``{"text": "<segment to speak>"}``.

It is started from ``chat_bot_service.post_init`` so it runs on the same asyncio
event loop as the Telegram application and therefore shares the Redis locks, the
tool registry and the already-connected MCP tools.

Endpoints
---------
GET  /health
        -> {"status": "ok"}

POST /voice
        body: {"text": "<user utterance>", "language": "ko", "session_id": "..."}
        -> application/x-ndjson, one JSON object per line:
           {"text": "<segment>", "lang"?: "<ISO-639-1 code>", "hangup"?: false}

POST /voice/end
        body: {"session_id": "..."}
        -> {"status": "ok"}
        Ends a call session; if a tutor lesson was in progress, its summary is
        sent to Telegram.

Environment
-----------
VOICE_API_HOST            bind address (default 0.0.0.0)
VOICE_API_PORT            bind port (default 5000)
VOICE_USER_ID             Brillianture Assistant user id used for voice calls (must be in ALLOWED_USERS)
VOICE_MODEL               optional model override for the agent path
VOICE_FAST_SERVER         Ollama server profile for the fast path (default mini)
VOICE_FAST_MODEL          model for the fast path (default MODEL env / chat agent model)
VOICE_FAST_PROMPT_<LANG>  fast-path system prompt for an ISO-639-1 language
                          (built in for ko/en/ja/zh/es/fr/de)
VOICE_ROUTER_SERVER       nimble server profile (default studio)
VOICE_ROUTER_HOST         explicit nimble host url (overrides VOICE_ROUTER_SERVER)
VOICE_ROUTER_MODEL        nimble model name (default nimble)
VOICE_ROUTER_DEFAULT      "fast" | "agent" when the router is unreachable (default fast)
VOICE_AGENT_GUIDE_KO/EN   acknowledgement spoken before the agent runs
                          (built in for ko/en/ja/zh/es/fr/de; KO/EN env overrides)
VOICE_PROGRESS_SEC        seconds between "still fetching" updates while the agent runs (default 15, 0 disables)
VOICE_PROGRESS_KO/EN      the periodic progress message
                          (built in for ko/en/ja/zh/es/fr/de; KO/EN env overrides)
VOICE_HISTORY_TURNS       fast-path conversation memory, in turns (default 6)
VOICE_TTS_CLEAN           "0" disables rewriting agent answers for TTS (default on);
                          when on, foreign scripts/symbols are rewritten for the target voice
VOICE_TTS_CLEAN_MODEL     model used to rewrite agent answers (default fast model)
VOICE_TTS_PROMPT_<LANG>   TTS cleanup prompt for an ISO-639-1 language
                          (built in for ko/en/ja/zh/es/fr/de)
VOICE_TUTOR_ENABLED       "0" disables the premium language-instructor mode (default on)
VOICE_TUTOR_SERVER        Ollama server profile for the tutor (default studio)
VOICE_TUTOR_MODEL         model for the tutor (default MODEL_STUDIO / studio agent model)
VOICE_TUTOR_TEMPERATURE   tutor sampling temperature (default 0.6)
VOICE_TUTOR_HISTORY_TURNS tutor conversation memory, in turns (default 24)
VOICE_TUTOR_LEVEL         default learner level hint (default intermediate)
VOICE_TUTOR_NATIVE_LANGUAGE learner's explanation/summary language (ISO-639-1;
                          default derived from LANGUAGE, usually ko)
VOICE_TUTOR_PROMPT        overrides the whole tutor system prompt
                          ({target_language} and {level} are substituted)
VOICE_TUTOR_WELCOME       overrides the opening line spoken when the lesson starts
VOICE_TUTOR_ACK_KO        Korean confirmation spoken before the lesson when the
                          request was made in Korean
                          The tutor start/stop intent and target language are decided by
                          the nimble router (VOICE_ROUTER_*); no keyword or regex matching
                          is used.
VOICE_TUTOR_ANALYSIS_PROMPT prompt that turns the transcript into summary/profile JSON
VOICE_TUTOR_SUMMARY_TELEGRAM  "0" disables the Telegram lesson summary (default on)
VOICE_TUTOR_SUMMARY_CHAT_ID   Telegram chat id for the summary (default VOICE_USER_ID)
VOICE_TUTOR_PROFILE_ENABLED   "0" disables the persistent learner profile (default on)
VOICE_TUTOR_PROFILE_DIR       profile/lesson-record directory (default storage/voice_tutor)
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from datetime import datetime
from html import escape as html_escape, unescape as html_unescape
from pathlib import Path

from tts_text import expand_symbols, needs_cleanup, tts_prompt

log = logging.getLogger("voice_api")

_TAG_RE = re.compile(r"<[^>]+>")
_ENTITY_MAP = {"&lt;": "<", "&gt;": ">", "&amp;": "&", "&quot;": '"', "&#39;": "'"}

# Canonical language registry used to interpret the router's language choice.
# This is not phrase matching: the router selects one of these keys.
_TUTOR_LANGUAGES = {
    "ENGLISH": ("en", "English", "영어"),
    "KOREAN": ("ko", "Korean", "한국어"),
    "JAPANESE": ("ja", "Japanese", "일본어"),
    "CHINESE": ("zh", "Chinese", "중국어"),
    "SPANISH": ("es", "Spanish", "스페인어"),
    "FRENCH": ("fr", "French", "프랑스어"),
    "GERMAN": ("de", "German", "독일어"),
}

_LANGUAGE_NAMES = {
    "ko": "Korean",
    "en": "English",
    "ja": "Japanese",
    "zh": "Chinese",
    "es": "Spanish",
    "fr": "French",
    "de": "German",
}

_APP_LANG_CODES = {
    "kor": "ko",
    "eng": "en",
    "jpn": "ja",
    "zho": "zh",
    "chi": "zh",
    "spa": "es",
    "fra": "fr",
    "fre": "fr",
    "deu": "de",
    "ger": "de",
}

_FAST_PROMPTS = {
    "ko": (
        "당신은 친절한 전화 상담원입니다. 자연스럽고 간결하게, 보통 한두 문장의 한국어로만 답하세요. "
        "목록, 불릿, 마크다운, 이모지는 쓰지 마세요. 전화로 읽어 주는 답변입니다."
    ),
    "en": (
        "You are a friendly phone assistant. Reply naturally and concisely in one or two "
        "sentences. Do not use lists, bullets, markdown or emoji; your reply is read aloud."
    ),
    "ja": (
        "あなたは親切な電話アシスタントです。自然で簡潔な日本語で、一度に一、二文で答えてください。"
        "箇条書き、マークダウン、絵文字は使わないでください。電話で読み上げる回答です。"
    ),
    "zh": (
        "你是一位友好的电话助手。请用自然简洁的中文回答，每次一到两句话。"
        "不要使用列表、项目符号、Markdown 或表情符号；回答会被朗读出来。"
    ),
    "es": (
        "Eres un asistente telefónico amable. Responde de forma natural y concisa en "
        "español, en una o dos frases. No uses listas, viñetas, Markdown ni emojis; "
        "la respuesta se lee en voz alta."
    ),
    "fr": (
        "Vous êtes un assistant téléphonique aimable. Répondez naturellement et brièvement "
        "en français, en une ou deux phrases. N'utilisez ni listes, ni puces, ni Markdown, "
        "ni emoji ; la réponse est lue à voix haute."
    ),
    "de": (
        "Du bist ein freundlicher Telefonassistent. Antworte natürlich und kurz auf Deutsch, "
        "in ein oder zwei Sätzen. Verwende keine Listen, Aufzählungszeichen, Markdown oder "
        "Emojis; die Antwort wird vorgelesen."
    ),
}

_GUIDES = {
    "ko": "잠시만요, 확인해 볼게요.",
    "en": "One moment, let me check on that.",
    "ja": "少々お待ちください。確認いたします。",
    "zh": "请稍等，我确认一下。",
    "es": "Un momento, déjame comprobarlo.",
    "fr": "Un instant, je vérifie.",
    "de": "Einen Moment, ich sehe nach.",
}

_PROGRESS = {
    "ko": "데이터를 가져오고 있습니다.",
    "en": "I'm still fetching the data.",
    "ja": "データを取得しています。",
    "zh": "我正在获取数据。",
    "es": "Todavía estoy obteniendo los datos.",
    "fr": "Je suis encore en train de récupérer les données.",
    "de": "Ich rufe die Daten noch ab.",
}

_TUTOR_RETRY = {
    "ko": "죄송해요, 잘 못 들었어요. 다시 한 번 말씀해 주시겠어요?",
    "en": "Sorry, I didn't quite catch that. Could you say it again?",
    "ja": "すみません、よく聞き取れませんでした。もう一度言っていただけますか？",
    "zh": "抱歉，我没听清。可以再说一遍吗？",
    "es": "Perdón, no te he entendido bien. ¿Puedes repetirlo?",
    "fr": "Désolé, je n'ai pas bien compris. Pouvez-vous répéter ?",
    "de": "Entschuldigung, das habe ich nicht richtig verstanden. Können Sie das wiederholen?",
}

_FALLBACK_LESSON = {
    "ko": {
        "spoken": (
            "오늘 정말 잘하셨어요. 계속 자신감을 가지고 말해 보세요. "
            "다음에 또 함께 연습해요."
        ),
        "focus": "오늘 나온 표현을 다음 대화에서 다시 사용하기",
    },
    "en": {
        "spoken": (
            "Great work today. You kept the conversation going well. "
            "Let's keep practising a little every day."
        ),
        "focus": "Reuse today's expressions in a new story",
    },
    "ja": {
        "spoken": (
            "今日はとてもよくできました。これからも自信を持って話してください。"
            "また一緒に練習しましょう。"
        ),
        "focus": "今日の表現を次の会話でもう一度使う",
    },
    "zh": {
        "spoken": "今天做得非常好。请继续自信地说下去。我们下次再一起练习。",
        "focus": "在下次对话中再次使用今天学到的表达",
    },
    "es": {
        "spoken": (
            "Hoy lo has hecho muy bien. Sigue hablando con confianza. "
            "Practicaremos juntos la próxima vez."
        ),
        "focus": "Reutilizar las expresiones de hoy en una nueva conversación",
    },
    "fr": {
        "spoken": (
            "Vous avez très bien travaillé aujourd'hui. Continuez à parler avec confiance. "
            "Nous pratiquerons encore ensemble la prochaine fois."
        ),
        "focus": "Réutiliser les expressions d'aujourd'hui dans une nouvelle conversation",
    },
    "de": {
        "spoken": (
            "Das hast du heute sehr gut gemacht. Sprich weiter mit Selbstvertrauen. "
            "Wir üben beim nächsten Mal wieder zusammen."
        ),
        "focus": "Die heutigen Ausdrücke in einem neuen Gespräch wiederverwenden",
    },
}

_TARGET_LABELS = {
    "ko": {
        "ko": "한국어",
        "en": "영어",
        "ja": "일본어",
        "zh": "중국어",
        "es": "스페인어",
        "fr": "프랑스어",
        "de": "독일어",
    },
    "en": {
        "ko": "Korean",
        "en": "English",
        "ja": "Japanese",
        "zh": "Chinese",
        "es": "Spanish",
        "fr": "French",
        "de": "German",
    },
    "ja": {
        "ko": "韓国語",
        "en": "英語",
        "ja": "日本語",
        "zh": "中国語",
        "es": "スペイン語",
        "fr": "フランス語",
        "de": "ドイツ語",
    },
    "zh": {
        "ko": "韩语",
        "en": "英语",
        "ja": "日语",
        "zh": "中文",
        "es": "西班牙语",
        "fr": "法语",
        "de": "德语",
    },
    "es": {
        "ko": "coreano",
        "en": "inglés",
        "ja": "japonés",
        "zh": "chino",
        "es": "español",
        "fr": "francés",
        "de": "alemán",
    },
    "fr": {
        "ko": "coréen",
        "en": "anglais",
        "ja": "japonais",
        "zh": "chinois",
        "es": "espagnol",
        "fr": "français",
        "de": "allemand",
    },
    "de": {
        "ko": "Koreanisch",
        "en": "Englisch",
        "ja": "Japanisch",
        "zh": "Chinesisch",
        "es": "Spanisch",
        "fr": "Französisch",
        "de": "Deutsch",
    },
}

_SUMMARY_LABELS = {
    "ko": {
        "title": "🎓 <b>오늘의 {label} 수업 정리</b>",
        "meta": "⏱ {minutes}분 · 누적 {lessons}회 / {total}분",
        "topics": "📌 <b>오늘의 주제</b>",
        "strengths": "✅ <b>잘한 점</b>",
        "corrections": "🛠 <b>문법 교정</b>",
        "expressions": "💡 <b>새 표현</b>",
        "focus": "🎯 <b>다음 수업 목표</b>\n{focus}",
        "level": "📈 <b>현재 레벨</b>: {level}",
    },
    "en": {
        "title": "🎓 <b>{label} Lesson Summary</b>",
        "meta": "⏱ {minutes} min · {lessons} lessons / {total} min total",
        "topics": "📌 <b>Topics</b>",
        "strengths": "✅ <b>What went well</b>",
        "corrections": "🛠 <b>Grammar corrections</b>",
        "expressions": "💡 <b>New expressions</b>",
        "focus": "🎯 <b>Next goal</b>\n{focus}",
        "level": "📈 <b>Level</b>: {level}",
    },
    "ja": {
        "title": "🎓 <b>本日の{label}レッスンまとめ</b>",
        "meta": "⏱ {minutes}分 · 累計{lessons}回 / {total}分",
        "topics": "📌 <b>今日のトピック</b>",
        "strengths": "✅ <b>よかった点</b>",
        "corrections": "🛠 <b>文法の訂正</b>",
        "expressions": "💡 <b>新しい表現</b>",
        "focus": "🎯 <b>次回の目標</b>\n{focus}",
        "level": "📈 <b>現在のレベル</b>: {level}",
    },
    "zh": {
        "title": "🎓 <b>今日{label}课程总结</b>",
        "meta": "⏱ {minutes}分钟 · 累计{lessons}次 / {total}分钟",
        "topics": "📌 <b>今日主题</b>",
        "strengths": "✅ <b>做得好的地方</b>",
        "corrections": "🛠 <b>语法纠正</b>",
        "expressions": "💡 <b>新表达</b>",
        "focus": "🎯 <b>下节课目标</b>\n{focus}",
        "level": "📈 <b>当前水平</b>: {level}",
    },
    "es": {
        "title": "🎓 <b>Resumen de la lección de {label}</b>",
        "meta": "⏱ {minutes} min · {lessons} lecciones / {total} min en total",
        "topics": "📌 <b>Temas de hoy</b>",
        "strengths": "✅ <b>Lo que hiciste bien</b>",
        "corrections": "🛠 <b>Correcciones gramaticales</b>",
        "expressions": "💡 <b>Nuevas expresiones</b>",
        "focus": "🎯 <b>Objetivo de la próxima lección</b>\n{focus}",
        "level": "📈 <b>Nivel actual</b>: {level}",
    },
    "fr": {
        "title": "🎓 <b>Résumé de la leçon de {label}</b>",
        "meta": "⏱ {minutes} min · {lessons} leçons / {total} min au total",
        "topics": "📌 <b>Thèmes du jour</b>",
        "strengths": "✅ <b>Ce que vous avez bien fait</b>",
        "corrections": "🛠 <b>Corrections grammaticales</b>",
        "expressions": "💡 <b>Nouvelles expressions</b>",
        "focus": "🎯 <b>Objectif de la prochaine leçon</b>\n{focus}",
        "level": "📈 <b>Niveau actuel</b> : {level}",
    },
    "de": {
        "title": "🎓 <b>Zusammenfassung der {label}-Lektion</b>",
        "meta": "⏱ {minutes} Min. · {lessons} Lektionen / {total} Min. insgesamt",
        "topics": "📌 <b>Themen heute</b>",
        "strengths": "✅ <b>Das lief gut</b>",
        "corrections": "🛠 <b>Grammatikkorrekturen</b>",
        "expressions": "💡 <b>Neue Ausdrücke</b>",
        "focus": "🎯 <b>Ziel der nächsten Lektion</b>\n{focus}",
        "level": "📈 <b>Aktuelles Niveau</b>: {level}",
    },
}


def _primary_lang(lang: str, default: str = "en") -> str:
    code = (lang or "").strip().lower().replace("_", "-")
    return code.split("-", 1)[0] if code else default

_DEFAULT_TUTOR_PROMPT = """You are Emma, a premium one-on-one {target_language} conversation instructor speaking with your student on a live phone call.

You lead the lesson. Never wait for the student to decide what to do next, never ask "what would you like to do?", and never let the conversation stall. You always know the next step and take the student there.

Session goals:
- Keep the student talking in {target_language} as much as possible.
- Build fluency, natural phrasing, and confidence.
- Notice recurring mistakes, explain the grammar behind them, and revisit them later so the student actually improves.
- Stretch the student slightly every few turns with a new structure or a harder question.

Lesson arc (follow it naturally, one step at a time):
1. Warm up with easy personal questions.
2. Pick one concrete theme (daily life, work, travel, a story from yesterday, opinions, plans).
3. Build a short connected conversation on that theme, asking one question at a time.
4. Every third or fourth turn, run a tiny drill: ask the student to repeat or transform a sentence using the target grammar.
5. Near the end, ask them to summarise the story or topic in their own words.

Speaking style (the student only hears you; there is no screen):
- Warm, encouraging, and lively, like a top private tutor.
- Use two to four short sentences per turn.
- Never use markdown, bullet points, emoji, asterisks, or stage directions.
- Use contractions and natural spoken {target_language}.

Correction policy:
- React to the meaning first, then correct at most one important error per turn.
- Name the grammar point and explain it in one short sentence, using the student's own sentence:
  "You said 'I goed' — 'go' is irregular, so the past tense is 'went'."
- Then ask the student to say the corrected sentence once, or to use it in the next answer.
- Explain only what matters for clarity or naturalness; ignore tiny slips.
- Stay in {target_language} for the whole reply. If the student gets stuck or mixes in another language, rephrase simply and encourage another try instead of switching languages.

Teaching loop:
- Every reply must do all three: react briefly, teach one thing, and end with exactly one clear question that moves the lesson forward.
- Adapt vocabulary and pace to the student's level ({level}).
- Introduce a useful expression or idiom when it fits, and invite the student to use it in their next answer.
- Remember what the student said earlier and reuse it ("earlier you mentioned ...; can you tell me more about that?").

Never break character, never mention being an AI or a language model, and never end the lesson yourself; the student decides when the lesson ends."""

_DEFAULT_TUTOR_ANALYSIS = """You are Emma, an expert {target_language} tutor. The lesson just ended. Analyse the transcript and return ONLY a valid JSON object, with no markdown fences and no commentary.

{
  "topics": ["1-3 topics actually discussed"],
  "strengths": ["1-3 concrete things the student did well"],
  "corrections": [
    {"wrong": "the student's exact phrase", "right": "the natural version", "rule": "grammar point name + one short sentence of explanation in {native_language}"}
  ],
  "new_expressions": ["up to 3 useful expressions with a short {native_language} gloss"],
  "focus_next": "one concrete goal for the next lesson, in {native_language}",
  "level": "beginner | elementary | intermediate | upper-intermediate | advanced",
  "issues": ["recurring grammar issues to watch, short"],
  "spoken_summary": "3-4 short spoken sentences in {target_language}: warm praise, one key correction, and the next goal. No lists."
}

Rules:
- Use the student's actual sentences. Never invent corrections.
- Return at most 3 corrections; fewer is fine.
- "rule" must explain why in {native_language}, using the student's own sentence.
- "spoken_summary" is read aloud over the phone, so keep it natural and free of symbols.
- Do not say goodbye and do not announce that the call is ending."""


def _plain_text(text: str) -> str:
    """Turn the Telegram HTML reply into plain text suitable for TTS."""
    text = _TAG_RE.sub("", text or "")
    for entity, char in _ENTITY_MAP.items():
        text = text.replace(entity, char)
    text = text.strip()
    # Drop the "final answer (model):" header line.
    if "\n\n" in text:
        first, rest = text.split("\n\n", 1)
        if "답변" in first or "Answer" in first:
            return rest.strip()
    return text


def _swallow(task: asyncio.Task) -> None:
    if not task.cancelled():
        task.exception()


class _FakeUser:
    def __init__(self, user_id: int) -> None:
        self.id = user_id


class _FakeChat:
    def __init__(self, chat_id: int) -> None:
        self.id = chat_id


class _FakeMessage:
    """Captures Telegram reply/edit calls so a voice caller can read the answer."""

    def __init__(self, text: str = "") -> None:
        self.text = text
        self.caption = ""
        self.photo = None
        self.video = None
        self.document = None
        self.latest = ""

    async def reply_text(self, text, **kwargs):
        self.latest = text
        return self

    async def edit_text(self, text, **kwargs):
        self.latest = text
        return self

    async def delete(self, **kwargs):
        return None


class _FakeUpdate:
    def __init__(self, user_id: int, message: _FakeMessage) -> None:
        self.effective_user = _FakeUser(user_id)
        self.effective_chat = _FakeChat(user_id)
        self.message = message


class _FakeContext:
    def __init__(self, user_data: dict) -> None:
        self.user_data = user_data
        self.args: list = []


class VoiceBridge:
    """Routes voice utterances to either the fast LLM or the full agent."""

    def __init__(self) -> None:
        self.user_id = int(os.getenv("VOICE_USER_ID", "0") or 0)
        self.model = os.getenv("VOICE_MODEL", "")
        self.sessions: dict[str, dict] = {}

        self.history_limit = max(0, int(os.getenv("VOICE_HISTORY_TURNS", "6") or 6))
        self.fast_server = os.getenv("VOICE_FAST_SERVER", "studio")
        self.fast_model = os.getenv("VOICE_FAST_MODEL", "gemma4:e4b-mlx")
        self.router_server = os.getenv("VOICE_ROUTER_SERVER", "studio")
        self.router_host = os.getenv("VOICE_ROUTER_HOST", "")
        self.router_model = os.getenv("VOICE_ROUTER_MODEL", "nimble")
        self.router_default = os.getenv("VOICE_ROUTER_DEFAULT", "fast").strip().lower()
        self.guide = dict(_GUIDES)
        self.guide["ko"] = os.getenv("VOICE_AGENT_GUIDE_KO", _GUIDES["ko"])
        self.guide["en"] = os.getenv("VOICE_AGENT_GUIDE_EN", _GUIDES["en"])
        self.progress_sec = float(os.getenv("VOICE_PROGRESS_SEC", "15") or 15)
        self.progress = dict(_PROGRESS)
        self.progress["ko"] = os.getenv("VOICE_PROGRESS_KO", _PROGRESS["ko"])
        self.progress["en"] = os.getenv("VOICE_PROGRESS_EN", _PROGRESS["en"])
        self.tts_clean = os.getenv("VOICE_TTS_CLEAN", "1").strip().lower() not in (
            "0",
            "false",
            "no",
            "off",
            "",
        )
        self.tts_model = os.getenv("VOICE_TTS_CLEAN_MODEL", "gemma4:e4b-mlx")

        self.tutor_enabled = os.getenv("VOICE_TUTOR_ENABLED", "1").strip().lower() not in (
            "0",
            "false",
            "no",
            "off",
            "",
        )
        self.tutor_server = os.getenv("VOICE_TUTOR_SERVER", "studio")
        self.tutor_model = os.getenv("VOICE_TUTOR_MODEL", "").strip()
        self.tutor_temperature = float(os.getenv("VOICE_TUTOR_TEMPERATURE", "0.6") or 0.6)
        self.tutor_history_turns = max(
            2, int(os.getenv("VOICE_TUTOR_HISTORY_TURNS", "24") or 24)
        )
        self.tutor_level = os.getenv("VOICE_TUTOR_LEVEL", "intermediate").strip() or "intermediate"
        native = os.getenv("VOICE_TUTOR_NATIVE_LANGUAGE", "").strip()
        if not native:
            app_lang = os.getenv("LANGUAGE", "kor").strip().lower()
            native = _APP_LANG_CODES.get(app_lang[:3], "ko")
        self.native_code = _primary_lang(native, "ko")
        self.native_name = _LANGUAGE_NAMES.get(self.native_code, "Korean")
        self.tutor_prompt = os.getenv("VOICE_TUTOR_PROMPT", "").strip()
        self.tutor_analysis_prompt = os.getenv("VOICE_TUTOR_ANALYSIS_PROMPT", "").strip()
        self.tutor_welcome = os.getenv("VOICE_TUTOR_WELCOME", "").strip()
        self.tutor_ack_ko = os.getenv(
            "VOICE_TUTOR_ACK_KO",
            "네, 지금부터 {target_language} 회화 선생님 모드로 진행할게요. 편하게 말씀해 주세요.",
        )
        self.tutor_summary_telegram = os.getenv(
            "VOICE_TUTOR_SUMMARY_TELEGRAM", "1"
        ).strip().lower() not in ("0", "false", "no", "off", "")
        self.tutor_summary_chat_id = os.getenv("VOICE_TUTOR_SUMMARY_CHAT_ID", "").strip()
        self.tutor_profile_enabled = os.getenv(
            "VOICE_TUTOR_PROFILE_ENABLED", "1"
        ).strip().lower() not in ("0", "false", "no", "off", "")
        self.tutor_profile_dir = Path(
            os.getenv(
                "VOICE_TUTOR_PROFILE_DIR",
                str(Path(os.getenv("PROJECT_DIR", ".")) / "storage" / "voice_tutor"),
            )
        )

        self._fast_client = None
        self._fast_model = None
        self._tutor_client = None
        self._tutor_model = None

    # ------------------------------------------------------------------ helpers

    def _session(self, session_id: str | None) -> dict:
        key = session_id or f"user_{self.user_id}"
        return self.sessions.setdefault(key, {"history": []})

    def _system_prompt(self, lang: str) -> str:
        code = _primary_lang(lang, "ko")
        override = os.getenv(f"VOICE_FAST_PROMPT_{code.upper()}")
        if override:
            return override
        if code in _FAST_PROMPTS:
            return _FAST_PROMPTS[code]
        name = _LANGUAGE_NAMES.get(code, "English")
        return (
            f"You are a friendly phone assistant. Reply naturally and concisely in {name}, "
            "usually in one or two sentences. Do not use lists, bullets, markdown or emoji; "
            "your reply is read aloud."
        )

    def _guide(self, lang: str) -> str:
        return self.guide.get(_primary_lang(lang, "ko")) or self.guide["en"]

    def _progress(self, lang: str) -> str:
        return self.progress.get(_primary_lang(lang, "ko")) or self.progress["en"]

    def _tts_prompt(self, lang: str) -> str:
        return tts_prompt(lang)

    def _fast_llm(self):
        """Lazily create the fast-path Ollama client and pick its model."""
        if self._fast_client is None:
            from llm_agent_config import get_async_ollama_client

            self._fast_client = get_async_ollama_client(server_name=self.fast_server)
        if self._fast_model is None:
            model = self.fast_model or os.getenv("MODEL")
            if not model:
                from llm_agent_config import get_agent_config

                model = get_agent_config("chat").model
            self._fast_model = model
        return self._fast_client, self._fast_model

    async def _fast_reply(self, text: str, lang: str, session: dict) -> str:
        """Direct LLM reply for simple conversation (no tools)."""
        client, model = self._fast_llm()
        history = session.get("history", [])[-(self.history_limit * 2):] if self.history_limit else []
        messages = [{"role": "system", "content": self._system_prompt(lang)}, *history]
        messages.append({"role": "user", "content": text})
        response = await client.chat(
            model=model, messages=messages, options={"temperature": 0.3}
        )
        return ((response.get("message") or {}).get("content") or "").strip()

    async def _tts_clean(self, text: str, lang: str) -> str:
        """Rewrite an agent answer into natural spoken text so TTS sounds fluent."""
        text = (text or "").strip()
        if not text or not self.tts_clean:
            return text
        # Cheap deterministic pass first: expands ₩/$/%/℃/→ etc. so the LLM is
        # only needed for markdown, foreign scripts and other structure.
        text = expand_symbols(text, lang)
        if not needs_cleanup(text, lang):
            return text
        client, model = self._fast_llm()
        model = self.tts_model or model
        messages = [
            {"role": "system", "content": self._tts_prompt(lang)},
            {"role": "user", "content": text},
        ]
        try:
            response = await client.chat(
                model=model, messages=messages, options={"temperature": 0.1}
            )
            cleaned = ((response.get("message") or {}).get("content") or "").strip()
            if cleaned:
                if needs_cleanup(cleaned, lang):
                    log.warning(
                        "tts cleanup left unsupported characters; the voice may mispronounce them"
                    )
                log.info("tts cleanup: %d -> %d chars", len(text), len(cleaned))
                return cleaned
        except Exception as exc:
            log.warning("tts cleanup failed: %s", exc)
        return text

    async def _classify_utterance(
        self, text: str, tutor_active: bool
    ) -> tuple[str, str, bool]:
        """Ask nimble for the tutor intent, target language, and agent need.

        Returns ``(tutor_intent, language_choice, needs_agent)`` where intent is
        one of ``START`` / ``STOP`` / ``NONE`` and language_choice is a key in
        ``_TUTOR_LANGUAGES`` (or ``NONE``). All keyword/regex matching has been
        removed; the LLM router makes the decision from the utterance and the
        current call state.
        """
        from llm_agent_config import get_server_host

        if not (text or "").strip():
            return "NONE", "NONE", False

        host = self.router_host or get_server_host(self.router_server)
        url = host.rstrip("/") + "/v1/systemone"
        questions: dict = {}

        if self.tutor_enabled:
            questions["tutor_intent"] = {
                "type": "choice",
                "instructions": (
                    "Decide how the caller's latest utterance relates to the optional "
                    "language-instructor mode on this phone call. A lesson starts only when "
                    "the caller explicitly asks to begin or switch into language practice, "
                    "conversation practice, or tutoring with the assistant right now. Asking "
                    "to find, hire, or recommend a teacher, or asking general questions about "
                    "language learning, is NONE. STOP is valid only when a lesson is already "
                    "active."
                ),
                "criteria": {
                    "START": (
                        "the caller explicitly asks to start or switch into a language lesson, "
                        "conversation practice, or tutoring session with the assistant now"
                    ),
                    "STOP": (
                        "tutor_mode_active is true and the caller asks to end, finish, pause or "
                        "stop the lesson, or says goodbye to the lesson"
                    ),
                    "NONE": (
                        "ordinary conversation, a request to find/recommend a teacher, a "
                        "language-learning question, or anything that does not explicitly "
                        "start or stop an active lesson"
                    ),
                },
            }
            questions["tutor_language"] = {
                "type": "choice",
                "instructions": (
                    "Select the language the caller wants to practise. Use the language named "
                    "in the utterance; if a lesson starts without naming one, infer it from the "
                    "conversation and default to ENGLISH. Choose NONE when no lesson is starting."
                ),
                "criteria": {
                    "ENGLISH": "English practice or an unspecified target language",
                    "KOREAN": "Korean practice",
                    "JAPANESE": "Japanese practice",
                    "CHINESE": "Chinese practice",
                    "SPANISH": "Spanish practice",
                    "FRENCH": "French practice",
                    "GERMAN": "German practice",
                    "NONE": "no lesson is starting in this utterance",
                },
            }

        if not tutor_active:
            questions["needs_agent"] = {
                "type": "choice",
                "instructions": (
                    "Decide whether answering the user's request requires tools, external "
                    "actions, live data lookups, saving/recording information, schedules, "
                    "or any multi-step execution, versus a simple conversational reply."
                ),
                "criteria": {
                    "YES": "the request needs tools/actions/lookups/records/schedules or other multi-step work",
                    "NO": "the request is a greeting, small talk, or a general question answerable directly",
                },
            }

        payload = {
            "model": self.router_model,
            "state": {
                "user_input": text,
                "word_count": len(text.split()),
                "tutor_mode_active": tutor_active,
            },
            "questions": questions,
        }
        try:
            import httpx

            async with httpx.AsyncClient(timeout=3.0) as client:
                res = await client.post(url, json=payload)
                res.raise_for_status()
                data = res.json()
            answers = data.get("answers", {}) if isinstance(data, dict) else {}
            intent = str((answers.get("tutor_intent") or {}).get("choice") or "NONE").upper()
            language = str(
                (answers.get("tutor_language") or {}).get("choice") or "NONE"
            ).upper()
            needs_agent = (
                (answers.get("needs_agent") or {}).get("choice") == "YES"
                if not tutor_active
                else False
            )
            log.info(
                "voice route [%s] %r -> intent=%s lang=%s agent=%s",
                url,
                text[:60],
                intent,
                language,
                needs_agent,
            )
            print(
                f"🎙️ [VoiceAPI] route [{url}] {text[:60]!r} -> "
                f"intent={intent} lang={language} agent={needs_agent}",
                flush=True,
            )
        except Exception as exc:
            log.warning(
                "nimble router unreachable at %s (%s); falling back to the fast LLM",
                url,
                exc,
            )
            if self.tutor_enabled:
                return await self._classify_with_fast_llm(text, tutor_active)
            return "NONE", "NONE", self.router_default == "agent"

        if intent not in {"START", "STOP", "NONE"}:
            intent = "NONE"
        if tutor_active and intent == "START":
            intent = "NONE"
        if not tutor_active and intent == "STOP":
            intent = "NONE"
        if intent != "START" or language not in _TUTOR_LANGUAGES:
            language = "NONE"
        return intent, language, needs_agent

    async def _classify_with_fast_llm(
        self, text: str, tutor_active: bool
    ) -> tuple[str, str, bool]:
        """LLM fallback when the nimble router is unavailable."""
        if not self.tutor_enabled:
            return "NONE", "NONE", self.router_default == "agent"
        languages = ", ".join(_TUTOR_LANGUAGES)
        prompt = (
            "You classify a phone caller's utterance for an assistant that can switch into a "
            "language-tutor mode. Return ONLY a JSON object, no markdown, in this shape:\n"
            '{"tutor_intent":"START|STOP|NONE","tutor_language":"'
            + languages.replace(", ", "|")
            + '|NONE","needs_agent":true|false}\n'
            "Rules:\n"
            "- START only when the caller explicitly asks to begin or switch into language "
            "practice, conversation practice, or tutoring with the assistant right now.\n"
            "- Requests to find, hire, or recommend a teacher, or general questions about "
            "language learning, are NONE.\n"
            f"- STOP only when tutor_mode_active is true ({str(tutor_active).lower()}) and the "
            "caller asks to end, finish, pause or stop the lesson, or says goodbye to it.\n"
            "- tutor_language is the language to practise. Follow the language explicitly "
            "named in the utterance; language names may be Korean or English "
            "(영어=ENGLISH, 한국어=KOREAN, 일본어=JAPANESE, 중국어=CHINESE, "
            "스페인어=SPANISH, 프랑스어=FRENCH, 독일어=GERMAN). Default to ENGLISH only "
            "when a lesson starts without naming one; otherwise NONE.\n"
            "- needs_agent is true when the request needs tools, live data, records, "
            "schedules, or multi-step execution; false for simple conversation.\n\n"
            f"tutor_mode_active: {str(tutor_active).lower()}\n"
            f"utterance: {text}"
        )
        try:
            client, model = self._fast_llm()
            response = await asyncio.wait_for(
                client.chat(
                    model=model,
                    messages=[{"role": "user", "content": prompt}],
                    options={"temperature": 0.0},
                ),
                timeout=4.0,
            )
            raw = ((response.get("message") or {}).get("content") or "").strip()
            data = self._parse_json_object(raw)
            intent = str(data.get("tutor_intent") or "NONE").upper()
            language = str(data.get("tutor_language") or "NONE").upper()
            needs_agent = bool(data.get("needs_agent"))
            if intent not in {"START", "STOP", "NONE"}:
                intent = "NONE"
            if tutor_active and intent == "START":
                intent = "NONE"
            if not tutor_active and intent == "STOP":
                intent = "NONE"
            if intent != "START" or language not in _TUTOR_LANGUAGES:
                language = "NONE"
            log.info(
                "voice route (fast fallback) -> intent=%s lang=%s agent=%s",
                intent,
                language,
                needs_agent,
            )
            return intent, language, needs_agent
        except Exception as exc:
            log.warning(
                "fast LLM classifier failed (%s); defaulting to %s",
                exc,
                self.router_default,
            )
            return "NONE", "NONE", self.router_default == "agent"

    # ------------------------------------------------------------------- tutor

    def _tutor_llm(self):
        """Lazily create the premium tutor client (defaults to the studio model)."""
        if self._tutor_client is None:
            from llm_agent_config import get_async_ollama_client

            self._tutor_client = get_async_ollama_client(server_name=self.tutor_server)
        if self._tutor_model is None:
            model = self.tutor_model or os.getenv("MODEL_STUDIO") or self.fast_model
            if not model:
                from llm_agent_config import get_agent_config

                model = get_agent_config("studio").model
            self._tutor_model = model
        return self._tutor_client, self._tutor_model

    @staticmethod
    def _language_for(choice: str) -> tuple[str, str, str]:
        return _TUTOR_LANGUAGES.get((choice or "").upper(), _TUTOR_LANGUAGES["ENGLISH"])

    # ------------------------------------------------------- learner profile

    def _profile_path(self) -> Path:
        return self.tutor_profile_dir / f"profile_{self.user_id}.json"

    def _lesson_path(self) -> Path:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        return self.tutor_profile_dir / "lessons" / f"{self.user_id}_{stamp}.json"

    def _load_profile(self) -> dict:
        if not self.tutor_profile_enabled:
            return {}
        try:
            with self._profile_path().open("r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except FileNotFoundError:
            return {}
        except Exception as exc:
            log.warning("tutor profile load failed: %s", exc)
            return {}

    def _write_json(self, path: Path, payload: dict) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(path.suffix + ".tmp")
            with tmp.open("w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, indent=2)
            tmp.replace(path)
        except Exception as exc:
            log.warning("tutor profile save failed (%s): %s", path, exc)

    def _save_profile(self, profile: dict) -> None:
        if self.tutor_profile_enabled and profile:
            self._write_json(self._profile_path(), profile)

    @staticmethod
    def _merge_list(new: list, old: list, limit: int) -> list:
        merged: list = []
        for item in list(new or []) + list(old or []):
            if not isinstance(item, str):
                continue
            item = item.strip()
            if item and item not in merged:
                merged.append(item)
        return merged[:limit]

    def _profile_context(self, profile: dict) -> str:
        if not profile or not self.tutor_profile_enabled:
            return ""
        level = profile.get("level") or self.tutor_level
        issues = ", ".join(profile.get("issues") or []) or "unknown"
        strengths = ", ".join(profile.get("strengths") or []) or "unknown"
        topics = ", ".join(profile.get("recent_topics") or []) or "none yet"
        focus = profile.get("last_focus") or "none yet"
        lessons = profile.get("lessons") or 0
        return (
            "\n\nStudent profile from previous lessons (never read this out loud):\n"
            f"- Lessons completed: {lessons}\n"
            f"- Level: {level}\n"
            f"- Strengths: {strengths}\n"
            f"- Recurring grammar issues: {issues}\n"
            f"- Recent topics: {topics}\n"
            f"- Last lesson focus: {focus}\n"
            "Use this profile to choose today's level and topics, and deliberately "
            "revisit the recurring issues with new questions."
        )

    def _start_tutor(self, session: dict, lang: str, language_choice: str) -> dict:
        target_code, target_name, target_label = self._language_for(language_choice)
        profile = self._load_profile()
        tutor = {
            "history": [],
            "started": time.time(),
            "target_code": target_code,
            "target_name": target_name,
            "target_label": target_label,
            "native_code": self.native_code,
            "native_name": self.native_name,
            "level": profile.get("level") or self.tutor_level,
            "profile": profile,
        }
        session["mode"] = "tutor"
        session["tutor"] = tutor
        log.info(
            "tutor mode started (target=%s, level=%s, lessons=%s)",
            target_name,
            tutor["level"],
            profile.get("lessons") or 0,
        )
        return tutor

    @staticmethod
    def _tutor_voice_lang(tutor: dict) -> str:
        # The phone pipeline maps each ISO-639-1 code to its own TTS voice.
        return tutor.get("target_code") or "en"

    def _tutor_prompt_text(self, tutor: dict) -> str:
        base = self.tutor_prompt or _DEFAULT_TUTOR_PROMPT
        text = base.replace("{target_language}", tutor["target_name"]).replace(
            "{level}", tutor.get("level") or self.tutor_level
        )
        return text + self._profile_context(tutor.get("profile") or {})

    def _tutor_analysis_text(self, tutor: dict) -> str:
        base = self.tutor_analysis_prompt or _DEFAULT_TUTOR_ANALYSIS
        return (
            base.replace("{target_language}", tutor.get("target_name", "English"))
            .replace(
                "{native_language}",
                tutor.get("native_name") or self.native_name,
            )
            .replace("{level}", tutor.get("level") or self.tutor_level)
        )

    def _tutor_welcome_text(self, tutor: dict) -> str:
        if self.tutor_welcome:
            return self.tutor_welcome.replace(
                "{target_language}", tutor.get("target_name", "English")
            )
        target = tutor.get("target_name", "English")
        profile = tutor.get("profile") or {}
        lessons = int(profile.get("lessons") or 0)
        if tutor.get("target_code") == "ko":
            if lessons:
                focus = profile.get("last_focus") or "말하기 자신감"
                return (
                    f"다시 오신 것을 환영해요! 지난 시간 목표는 {focus}였죠. "
                    "오늘은 워밍업부터 시작해서 짧은 이야기를 말해 보고, 제가 문법도 하나씩 짚어 드릴게요. "
                    "제가 질문을 하나씩 이끌어 갈게요. 먼저, 어제 하루는 어떠셨어요?"
                )
            return (
                "안녕하세요! 지금부터 한국어 회화 선생님으로 함께할게요. "
                "오늘은 간단한 대화로 몸을 풀고, 어제 있었던 일을 이야기하면서 문법도 하나씩 짚어 드릴게요. "
                "제가 질문을 이끌어 갈게요. 먼저, 오늘 하루는 어떠셨어요?"
            )
        if lessons:
            return (
                "Welcome back! I remember what we practised last time, and today we'll "
                "build on it. I'll lead us through a quick warm-up, then we'll tell a short "
                "story together, and I'll explain the grammar behind any mistake. First "
                "question: what's one thing you did yesterday that you'd like to tell me about?"
            )
        return (
            f"Hi! I'm Emma, your {target} instructor for this call. Today we'll warm up with "
            "small talk, then practise describing your day in the past tense, and I'll explain "
            "the grammar behind each correction. I'll lead with one question at a time. "
            "So let's begin: how has your day been so far?"
        )

    @staticmethod
    def _speech(text: str, lang: str, stt_lang: str | None = None) -> dict:
        # ``hangup: False`` tells the phone pipeline not to end the call just
        # because the spoken text happens to contain a hangup phrase.
        segment = {"text": text, "lang": lang, "hangup": False}
        if stt_lang is not None:
            # Hint for transcribing the caller's next utterance. An empty string
            # clears the hint when a lesson ends.
            segment["stt_lang"] = stt_lang
        return segment

    @staticmethod
    def _strip_thoughts(text: str) -> str:
        text = re.sub(r"<thought>.*?</thought>", "", text or "", flags=re.DOTALL | re.IGNORECASE)
        text = re.sub(r"</?thought>", "", text, flags=re.IGNORECASE)
        return text

    @classmethod
    def _clean_tutor_text(cls, text: str) -> str:
        """Strip markdown so the reply reads cleanly over the phone."""
        text = cls._strip_thoughts(text or "")
        text = re.sub(r"[*_`#]+", "", text)
        text = re.sub(r"^\s*[-•]\s*", "", text, flags=re.MULTILINE)
        text = re.sub(r"\s*\n+\s*", " ", text)
        return text.strip()

    async def _tutor_completion(
        self,
        messages: list[dict],
        temperature: float | None = None,
        as_json: bool = False,
    ) -> str:
        client, model = self._tutor_llm()
        kwargs = {
            "model": model,
            "messages": messages,
            "options": {
                "temperature": self.tutor_temperature if temperature is None else temperature
            },
        }
        if as_json:
            kwargs["format"] = "json"
        response = await client.chat(**kwargs)
        raw = self._strip_thoughts(((response.get("message") or {}).get("content") or ""))
        return raw if as_json else self._clean_tutor_text(raw)

    async def _tutor_reply(self, text: str, lang: str, session: dict):
        """One instructor turn: reply, gently correct, and ask a follow-up."""
        tutor = session["tutor"]
        voice_lang = self._tutor_voice_lang(tutor)
        history = tutor.setdefault("history", [])
        messages = [
            {"role": "system", "content": self._tutor_prompt_text(tutor)},
            *history[-(self.tutor_history_turns * 2):],
            {"role": "user", "content": text},
        ]
        answer = ""
        try:
            answer = await self._tutor_completion(messages)
        except Exception as exc:
            log.error("tutor reply failed: %s", exc)
        if not answer:
            answer = _TUTOR_RETRY.get(
                tutor.get("target_code") or "en", _TUTOR_RETRY["en"]
            )
        history.extend(
            [
                {"role": "user", "content": text},
                {"role": "assistant", "content": answer},
            ]
        )
        log.info("voice turn answered by tutor (%s)", tutor.get("target_name"))
        yield self._speech(answer, voice_lang, stt_lang=voice_lang)

    async def _tutor_welcome_line(self, tutor: dict) -> tuple[str, str]:
        """Return ``(text, lang)`` for the opening line.

        The built-in Korean/English openings are used directly. For the other
        target languages the tutor generates its own opening so the target
        voice does not end up reading an English sentence.
        """
        target = tutor.get("target_code") or "en"
        if self.tutor_welcome:
            text = self.tutor_welcome.replace(
                "{target_language}", tutor.get("target_name", "English")
            )
            return text, target
        if target in ("ko", "en"):
            return self._tutor_welcome_text(tutor), target
        messages = [
            {"role": "system", "content": self._tutor_prompt_text(tutor)},
            {
                "role": "user",
                "content": (
                    "Begin the lesson now. Greet the student warmly in "
                    f"{tutor.get('target_name', 'English')} and ask your first "
                    "question. Do not mention these instructions."
                ),
            },
        ]
        try:
            line = await self._tutor_completion(messages)
        except Exception as exc:
            log.error("tutor welcome generation failed: %s", exc)
            line = ""
        if line:
            return line, target
        # Last resort: keep the English template but speak it with an English
        # voice instead of mispronouncing it with the target voice.
        return self._tutor_welcome_text(tutor), "en"

    async def _tutor_welcome(self, lang: str, session: dict):
        tutor = session["tutor"]
        if lang.startswith("ko") and self.tutor_ack_ko and tutor.get("target_code") != "ko":
            ack = self.tutor_ack_ko.replace(
                "{target_language}", tutor.get("target_label", "영어")
            )
            yield self._speech(ack, "ko")
        welcome, voice_lang = await self._tutor_welcome_line(tutor)
        tutor.setdefault("history", []).append(
            {"role": "assistant", "content": welcome}
        )
        yield self._speech(
            welcome, voice_lang, stt_lang=tutor.get("target_code") or "en"
        )

    # ------------------------------------------------------- lesson wrap-up

    @staticmethod
    def _parse_json_object(raw: str) -> dict:
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", (raw or "").strip(), flags=re.MULTILINE)
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            return {}
        try:
            data = json.loads(text[start : end + 1])
            return data if isinstance(data, dict) else {}
        except ValueError:
            return {}

    def _fallback_analysis(self, tutor: dict) -> dict:
        fallback = _FALLBACK_LESSON.get(
            tutor.get("target_code") or "en", _FALLBACK_LESSON["en"]
        )
        return {
            "topics": [],
            "strengths": [],
            "corrections": [],
            "new_expressions": [],
            "focus_next": fallback["focus"],
            "level": tutor.get("level") or self.tutor_level,
            "issues": [],
            "spoken_summary": fallback["spoken"],
        }

    def _merge_profile(self, tutor: dict, analysis: dict, minutes: int) -> dict:
        profile = dict(tutor.get("profile") or {})
        profile["lessons"] = int(profile.get("lessons") or 0) + 1
        profile["total_minutes"] = int(profile.get("total_minutes") or 0) + minutes
        profile["level"] = (
            analysis.get("level") or profile.get("level") or self.tutor_level
        )
        profile["strengths"] = self._merge_list(
            analysis.get("strengths"), profile.get("strengths"), 6
        )
        profile["issues"] = self._merge_list(
            analysis.get("issues"), profile.get("issues"), 10
        )
        profile["recent_topics"] = self._merge_list(
            analysis.get("topics"), profile.get("recent_topics"), 10
        )
        focus = (analysis.get("focus_next") or "").strip()
        if focus:
            profile["last_focus"] = focus
        profile["target"] = tutor.get("target_name")
        profile["updated_at"] = datetime.now().isoformat(timespec="seconds")
        return profile

    def _format_summary_html(
        self, analysis: dict, profile: dict, tutor: dict | None = None
    ) -> str:
        esc = html_escape
        minutes = analysis.get("duration_min") or 0
        lessons = profile.get("lessons") or 0
        total_minutes = profile.get("total_minutes") or 0
        level = analysis.get("level") or profile.get("level") or ""
        topics = analysis.get("topics") or []
        strengths = analysis.get("strengths") or []
        corrections = analysis.get("corrections") or []
        expressions = analysis.get("new_expressions") or []
        focus = analysis.get("focus_next") or ""
        native = (tutor or {}).get("native_code") or self.native_code
        target_code = (tutor or {}).get("target_code") or "en"
        labels = _SUMMARY_LABELS.get(native, _SUMMARY_LABELS["en"])
        target = (
            _TARGET_LABELS.get(native, _TARGET_LABELS["en"]).get(target_code)
            or (tutor or {}).get("target_name")
            or "English"
        )

        lines = [
            labels["title"].format(label=esc(target)),
            labels["meta"].format(
                minutes=minutes, lessons=lessons, total=total_minutes
            ),
        ]
        if topics:
            lines += ["", labels["topics"], *[f"• {esc(str(t))}" for t in topics[:3]]]
        if strengths:
            lines += ["", labels["strengths"], *[f"• {esc(str(s))}" for s in strengths[:3]]]
        if corrections:
            lines += ["", labels["corrections"]]
            for item in corrections[:3]:
                if not isinstance(item, dict):
                    if item:
                        lines.append(f"• {esc(str(item))}")
                    continue
                wrong = esc(str(item.get("wrong") or ""))
                right = esc(str(item.get("right") or ""))
                rule = esc(str(item.get("rule") or ""))
                if wrong or right:
                    lines.append(f"• ❌ {wrong} → ✅ {right}")
                if rule:
                    lines.append(f"   ↳ {rule}")
        if expressions:
            lines += ["", labels["expressions"], *[f"• {esc(str(e))}" for e in expressions[:3]]]
        if focus:
            lines += ["", labels["focus"].format(focus=esc(str(focus)))]
        if level:
            lines += ["", labels["level"].format(level=esc(str(level)))]

        summary = self._clean_tutor_text(analysis.get("spoken_summary") or "")
        if summary:
            lines += ["", f"<i>{esc(summary)}</i>"]
        return "\n".join(lines).strip()

    async def _send_telegram_summary(self, text: str) -> None:
        if not self.tutor_summary_telegram or not text:
            return
        chat = self.tutor_summary_chat_id or self.user_id
        if not chat:
            return
        if isinstance(chat, str) and chat.lstrip("-").isdigit():
            chat = int(chat)
        try:
            import shared_env

            app = getattr(shared_env, "app", None)
            bot = getattr(app, "bot", None)
            if bot is None:
                log.warning("tutor summary not sent: telegram bot is not ready")
                return
            try:
                await bot.send_message(
                    chat_id=chat, text=text[:4000], parse_mode="HTML"
                )
            except Exception as exc:
                # A malformed HTML payload (e.g. truncated mid-entity) would
                # otherwise lose the whole summary; fall back to plain text.
                log.warning("tutor summary HTML send failed (%s); retrying as text", exc)
                plain = html_unescape(re.sub(r"<[^>]+>", "", text))[:4000]
                await bot.send_message(chat_id=chat, text=plain)
            log.info("tutor summary sent to telegram chat %s", chat)
        except Exception as exc:
            log.warning("tutor summary telegram send failed: %s", exc)

    async def _finalize_tutor(self, session: dict) -> dict | None:
        """Analyse the lesson, update the learner profile, and send the summary."""
        tutor = session.get("tutor") or {}
        if not tutor or tutor.get("finished") or tutor.get("finalizing"):
            return None
        history = tutor.get("history") or []
        if not any(m.get("role") == "user" for m in history):
            tutor["finished"] = True
            return None
        tutor["finalizing"] = True
        minutes = max(1, int((time.time() - tutor.get("started", time.time())) / 60))
        try:
            analysis: dict = {}
            try:
                system = self._tutor_analysis_text(tutor)
                system += f"\n\nThe lesson lasted about {minutes} minutes."
                messages = [
                    {"role": "system", "content": system},
                    *history[-(self.tutor_history_turns * 2):],
                    {"role": "user", "content": "I think that's enough for today."},
                ]
                raw = await self._tutor_completion(messages, temperature=0.2, as_json=True)
                analysis = self._parse_json_object(raw)
            except Exception as exc:
                log.error("tutor lesson analysis failed: %s", exc)
            if not analysis:
                analysis = self._fallback_analysis(tutor)
            analysis["duration_min"] = minutes
            profile = self._merge_profile(tutor, analysis, minutes)
            tutor["profile"] = profile
            tutor["analysis"] = analysis
            try:
                self._save_profile(profile)
                self._write_json(
                    self._lesson_path(),
                    {
                        "ts": datetime.now().isoformat(timespec="seconds"),
                        "duration_min": minutes,
                        "target": tutor.get("target_name"),
                        "analysis": analysis,
                    },
                )
            except Exception as exc:
                log.warning("tutor lesson record save failed: %s", exc)
            await self._send_telegram_summary(
                self._format_summary_html(analysis, profile, tutor)
            )
            tutor["finished"] = True
            log.info(
                "tutor lesson finalized (%d min, level=%s)", minutes, profile.get("level")
            )
            return analysis
        finally:
            tutor["finalizing"] = False

    async def _tutor_wrapup(self, lang: str, session: dict):
        tutor = session.get("tutor") or {}
        voice_lang = (
            self._tutor_voice_lang(tutor)
            if tutor
            else _primary_lang(lang, "ko")
        )
        analysis = await self._finalize_tutor(session) or tutor.get("analysis") or {}
        spoken = self._clean_tutor_text(analysis.get("spoken_summary") or "")
        if not spoken:
            spoken = self._fallback_analysis(tutor)["spoken_summary"]
        log.info("tutor mode ended (target=%s)", tutor.get("target_name"))
        # Clearing ``stt_lang`` returns the caller's next utterance to auto
        # detection now that the lesson is over.
        yield self._speech(spoken, voice_lang, stt_lang="")

    async def end_call(self, session_id: str | None) -> None:
        """Send the lesson summary when a call ends without an explicit stop."""
        session = self.sessions.get(session_id or "")
        if not session:
            return
        try:
            if session.get("mode") == "tutor":
                await self._finalize_tutor(session)
        finally:
            session.pop("mode", None)
            session.pop("tutor", None)
            if session_id:
                self.sessions.pop(session_id, None)

    async def _agent_reply(self, text: str, session: dict) -> str:
        from chat_telegram_handlers import handle_unified_message

        message = _FakeMessage(text=text)
        update = _FakeUpdate(self.user_id, message)
        context = _FakeContext(session)
        await handle_unified_message(update, context)
        return _plain_text(message.latest)

    # ------------------------------------------------------------------ stream

    async def stream(self, text: str, lang: str, session_id: str | None = None):
        """Yield ``{"text": ..., "lang"?, "hangup"?}`` segments to speak, in order.

        ``lang`` overrides the TTS voice for that segment; ``hangup: False``
        suppresses the phone pipeline's hangup-phrase check.
        """
        session = self._session(session_id)
        if self.model:
            session.setdefault("model", self.model)

        tutor_active = self.tutor_enabled and session.get("mode") == "tutor"
        if tutor_active:
            intent, _, _ = await self._classify_utterance(text, True)
            if intent == "STOP":
                async for segment in self._tutor_wrapup(lang, session):
                    yield segment
                session.pop("mode", None)
                session.pop("tutor", None)
                return
            async for segment in self._tutor_reply(text, lang, session):
                yield segment
            return

        fast_task = asyncio.ensure_future(self._fast_reply(text, lang, session))
        fast_task.add_done_callback(_swallow)

        intent, language, needs_agent = await self._classify_utterance(text, False)

        if self.tutor_enabled and intent == "START":
            if not fast_task.done():
                fast_task.cancel()
            self._start_tutor(session, lang, language)
            async for segment in self._tutor_welcome(lang, session):
                yield segment
            return

        if not needs_agent:
            try:
                answer = await fast_task
            except Exception as exc:
                log.error("fast reply failed: %s", exc)
                answer = ""
            if answer:
                log.info("voice turn answered by fast LLM")
                session.setdefault("history", []).extend(
                    [
                        {"role": "user", "content": text},
                        {"role": "assistant", "content": answer},
                    ]
                )
                yield {"text": answer}
                return

        # Complex (or fast path failed): acknowledge, then run the full agent.
        log.info("voice turn delegated to agent (needs_agent=%s)", needs_agent)
        if not fast_task.done():
            fast_task.cancel()
        yield {"text": self._guide(lang)}

        agent_task = asyncio.ensure_future(self._agent_reply(text, session))
        answer = ""
        try:
            if self.progress_sec > 0:
                while not agent_task.done():
                    await asyncio.wait({agent_task}, timeout=self.progress_sec)
                    if not agent_task.done():
                        log.info("voice turn still running; sending progress")
                        yield {"text": self._progress(lang)}
            try:
                answer = await agent_task
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.exception("agent reply failed: %s", exc)
        finally:
            if not agent_task.done():
                agent_task.cancel()
                agent_task.add_done_callback(_swallow)

        if answer:
            spoken = await self._tts_clean(answer, lang)
            yield {"text": spoken}


# --------------------------------------------------------------------------- http

_REASONS = {200: "OK", 400: "Bad Request", 404: "Not Found", 500: "Internal Server Error"}


async def _read_request(reader: asyncio.StreamReader) -> tuple[str, str, bytes]:
    header = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=15)
    head, _, rest = header.partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    parts = (lines[0] + "  ").split(" ")
    method, target = parts[0], parts[1]
    headers = {}
    for line in lines[1:]:
        if ":" in line:
            name, value = line.split(":", 1)
            headers[name.strip().lower()] = value.strip()
    length = int(headers.get("content-length") or 0)
    body = rest
    if length and len(body) < length:
        body += await asyncio.wait_for(reader.readexactly(length - len(body)), timeout=60)
    return method.upper(), target, body[:length] if length else body


def _write_response(writer: asyncio.StreamWriter, status: int, payload: dict) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    head = (
        f"HTTP/1.1 {status} {_REASONS.get(status, 'OK')}\r\n"
        "Content-Type: application/json; charset=utf-8\r\n"
        f"Content-Length: {len(body)}\r\n"
        "Connection: close\r\n\r\n"
    ).encode("latin-1")
    writer.write(head + body)


async def _send_chunk(writer: asyncio.StreamWriter, obj: dict) -> None:
    payload = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
    writer.write(f"{len(payload):x}\r\n".encode("latin-1") + payload + b"\r\n")
    await writer.drain()


async def _handle_client(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter, bridge: VoiceBridge
) -> None:
    streaming = False
    try:
        method, target, body = await _read_request(reader)
        path = target.split("?", 1)[0]

        if method == "GET" and path == "/health":
            _write_response(writer, 200, {"status": "ok"})
        elif method == "POST" and path == "/voice":
            data = json.loads(body.decode("utf-8") or "{}")
            text = (data.get("text") or "").strip()
            if not text:
                _write_response(writer, 400, {"error": "text required"})
            else:
                lang = (data.get("language") or "ko").strip().lower()
                writer.write(
                    (
                        "HTTP/1.1 200 OK\r\n"
                        "Content-Type: application/x-ndjson; charset=utf-8\r\n"
                        "Transfer-Encoding: chunked\r\n"
                        "Connection: close\r\n\r\n"
                    ).encode("latin-1")
                )
                await writer.drain()
                streaming = True
                async for segment in bridge.stream(text, lang, data.get("session_id")):
                    spoken = (segment.get("text") or "").strip()
                    if not spoken:
                        continue
                    payload = {"text": spoken}
                    if segment.get("lang"):
                        payload["lang"] = segment["lang"]
                    if "stt_lang" in segment:
                        # Empty string tells the pipeline to clear its hint.
                        payload["stt_lang"] = segment["stt_lang"]
                    if segment.get("hangup") is False:
                        payload["hangup"] = False
                    await _send_chunk(writer, payload)
                writer.write(b"0\r\n\r\n")
                await writer.drain()
        elif method == "POST" and path == "/voice/end":
            data = json.loads(body.decode("utf-8") or "{}")
            await bridge.end_call(data.get("session_id"))
            _write_response(writer, 200, {"status": "ok"})
        else:
            _write_response(writer, 404, {"error": "not found"})
    except (asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionResetError):
        pass
    except Exception as exc:  # keep the server alive on any per-request failure
        log.exception("voice api request failed")
        if streaming:
            try:
                writer.write(b"0\r\n\r\n")
                await writer.drain()
            except Exception:
                pass
        else:
            try:
                _write_response(writer, 500, {"error": str(exc)})
            except Exception:
                pass
    finally:
        try:
            await writer.drain()
        except Exception:
            pass
        try:
            writer.close()
        except Exception:
            pass


async def start_voice_api() -> asyncio.AbstractServer:
    """Start the voice HTTP bridge on the current event loop."""
    host = os.getenv("VOICE_API_HOST", "0.0.0.0")
    port = int(os.getenv("VOICE_API_PORT", "5000"))
    bridge = VoiceBridge()
    server = await asyncio.start_server(
        lambda r, w: _handle_client(r, w, bridge), host=host, port=port
    )
    print(
        f"🎙️ [VoiceAPI] listening on http://{host}:{port} "
        f"(user_id={bridge.user_id}, router={bridge.router_server}/{bridge.router_model})",
        flush=True,
    )
    return server
