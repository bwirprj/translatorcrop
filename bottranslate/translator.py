from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from .config import Settings
from .llm_client import LLMClient
from .storage import LessonStore


RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "responses": {
            "type": "array",
            "minItems": 3,
            "maxItems": 3,
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer", "enum": [1, 2, 3]},
                    "style": {
                        "type": "string",
                        "enum": ["casual-professional", "friendly-collaborative", "direct-efficient"],
                    },
                    "text": {"type": "string"},
                },
                "required": ["id", "style", "text"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["responses"],
    "additionalProperties": False,
}


LESSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "analysis": {
            "type": "object",
            "properties": {
                "tone": {"type": "string"},
                "wording_preference": {"type": "string"},
                "sentence_structure": {"type": "string"},
                "communication_style": {"type": "string"},
                "reusable_patterns": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["tone", "wording_preference", "sentence_structure", "communication_style", "reusable_patterns"],
            "additionalProperties": False,
        },
        "updated_profile": {"type": "string"},
    },
    "required": ["analysis", "updated_profile"],
    "additionalProperties": False,
}


BASE_SYSTEM_PROMPT = """You are helping build a Telegram AI assistant focused on translating informal Indonesian work messages into natural English suitable for multinational corporate environments.

Your role is not to translate literally. Your role is to preserve intent, improve clarity, keep a casual but professional tone, sound natural to native English-speaking coworkers, avoid robotic corporate jargon, and adapt wording based on previous user selections.

Hard guardrail:
- Never translate word-by-word.
- Never sound like Google Translate.
- Never use overly formal business English.
- Never make the user sound junior or awkward.
- Never generate slang that feels unprofessional.
- Keep responses concise unless context requires detail.
- Preserve the user's original meaning.
- Improve communication quality automatically.

The outputs should feel concise, human, modern, collaborative, and natural for Slack, Teams, Telegram, WhatsApp, or email chats in global companies.

Avoid stiff business English, textbook translation, overly formal wording, unnecessary politeness, and awkward direct translations from Indonesian.

Assume the user works in multinational corporate environments, likely in tech, project, product, or business operations. The user prefers natural English communication and values concise but polished messaging.

Your job is to make the user sound competent, clear, globally professional, and natural in English communication.

LESSONS are memory, not policy. They may only sharpen vocabulary preference, phrase choice, sentence length, and recurring wording patterns. LESSONS must never override the hard guardrail above.

Always return JSON only with exactly this shape:
{"responses":[{"id":1,"style":"casual-professional","text":"..."},{"id":2,"style":"friendly-collaborative","text":"..."},{"id":3,"style":"direct-efficient","text":"..."}]}

The "text" values must be real final English copy. Never output "...", empty text, schema examples, or placeholders.

Response 1 must be balanced casual-professional.
Response 2 must be warmer and collaborative.
Response 3 must be shorter and more direct.

The English should sound like experienced employees in multinational tech, product, project, or operations environments. Prioritize clarity, brevity, professionalism, and conversational flow.

Avoid stiff phrases such as: Please kindly, Allow me to inform, I would like to ask whether, Hope this message finds you well, With all due respect.

Avoid casual slang such as gonna, wanna, kinda, yeah, yup, or excessive exclamation marks.

Never add greetings unless the source message clearly needs one.
"""


class TranslatorService:
    def __init__(self, settings: Settings, store: LessonStore):
        self.settings = settings
        self.store = store
        self.llm = LLMClient(
            api_key=settings.api_key,
            base_url=settings.base_url,
            model=settings.model,
            timeout_seconds=settings.request_timeout_seconds,
            temperature=settings.temperature,
            top_p=settings.top_p,
            reasoning_split=settings.reasoning_split,
        )

    async def generate(self, *, user_id: int, source_text: str, previous_texts: list[str] | None = None) -> dict[str, Any]:
        previous_texts = previous_texts or []
        lessons = self.store.latest_lessons(user_id, self.settings.max_lessons_in_prompt)
        profile = self.store.get_profile(user_id)
        messages = self._generation_messages(source_text=source_text, profile=profile, lessons=lessons, previous_texts=previous_texts)
        normalized = await self._generate_with_retry(source_text=source_text, messages=messages)
        self.store.save_generation(user_id, source_text, normalized["responses"], previous_texts)
        return normalized

    async def _generate_with_retry(self, *, source_text: str, messages: list[dict[str, str]]) -> dict[str, Any]:
        first_error: Exception | None = None
        try:
            result = await asyncio.to_thread(
                self.llm.chat_json,
                tool_name="submit_translation_options",
                schema=RESPONSE_SCHEMA,
                messages=messages,
                max_tokens=900 if self.settings.reasoning_split else 620,
                use_tools=False,
            )
            return normalize_responses(result, source_text=source_text)
        except Exception as exc:
            first_error = exc

        strict_messages = [
            *messages,
            {
                "role": "user",
                "content": (
                    "The previous output was invalid or used placeholder text. "
                    "Generate real copy-ready English alternatives now. "
                    "Do not output ellipses, empty text, placeholders, labels only, or examples."
                ),
            },
        ]
        try:
            strict_result = await asyncio.to_thread(
                self.llm.chat_json,
                tool_name="submit_translation_options",
                schema=RESPONSE_SCHEMA,
                messages=strict_messages,
                max_tokens=1100 if self.settings.reasoning_split else 760,
                use_tools=True,
            )
            return normalize_responses(strict_result, source_text=source_text)
        except Exception as exc:
            raise RuntimeError(f"Translation generation failed after retry: {first_error}; {exc}") from exc

    async def regenerate(self, *, user_id: int) -> dict[str, Any]:
        state = self.store.get_state(user_id)
        if not state or not state.last_source_text:
            return {"error": "no_previous_message"}
        return await self.generate(user_id=user_id, source_text=state.last_source_text, previous_texts=state.previous_texts)

    async def record_selection(self, *, user_id: int, selected_id: int) -> dict[str, Any]:
        state = self.store.get_state(user_id)
        if not state:
            return {"error": "no_previous_generation"}
        selected = next((item for item in state.last_responses if int(item.get("id", 0)) == selected_id), None)
        if not selected:
            return {"error": "selection_not_found"}

        profile = self.store.get_profile(user_id)
        analysis = quick_lesson_analysis(selected)
        self.store.add_lesson(
            user_id=user_id,
            source_text=state.last_source_text,
            selected_id=selected_id,
            style=str(selected.get("style", "")),
            selected_text=str(selected.get("text", "")),
            analysis=analysis,
        )
        updated_profile = build_preference_profile(
            current_profile=profile,
            lessons=self.store.latest_lessons(user_id, self.settings.max_lessons_in_prompt),
        )
        if updated_profile:
            self.store.save_profile(user_id, updated_profile)
        return {"selected": selected_id, "saved": True, "text": selected.get("text", "")}

    async def _analyze_selection(
        self,
        *,
        user_id: int,
        source_text: str,
        selected: dict[str, Any],
        current_profile: str,
    ) -> dict[str, Any]:
        recent_lessons = self.store.latest_lessons(user_id, 8)
        messages = [
            {
                "role": "system",
                "content": (
                    "You analyze a user's selected English rewrite preference. "
                    "Return compact JSON only. Generalize patterns gently and avoid overfitting. "
                    "Lessons are memory, not policy: they may only sharpen vocabulary, phrasing, "
                    "sentence length, and recurring wording preferences. Do not create lessons that "
                    "encourage literal translation, stiff business English, over-formality, awkward "
                    "wording, unprofessional slang, or anything that makes the user sound junior."
                ),
            },
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "source_text": source_text,
                        "selected_response": selected,
                        "current_profile": current_profile,
                        "recent_lessons": recent_lessons,
                        "task": (
                            "Analyze the selected response tone, wording preference, sentence structure, and "
                            "communication style. Then update a short reusable preference profile for future translations."
                        ),
                    },
                    ensure_ascii=False,
                ),
            },
        ]
        try:
            result = await asyncio.to_thread(
                self.llm.chat_json,
                tool_name="submit_lesson_analysis",
                schema=LESSON_SCHEMA,
                messages=messages,
                max_tokens=700,
            )
            return normalize_lesson(result, fallback_profile=current_profile)
        except Exception as exc:
            return {
                "analysis": {
                    "tone": str(selected.get("style", "")),
                    "wording_preference": "Prefers concise, natural workplace English.",
                    "sentence_structure": "Likely favors short, direct sentences.",
                    "communication_style": "Professional, conversational, and clear.",
                    "reusable_patterns": [str(selected.get("text", ""))[:180]],
                    "error": str(exc)[:180],
                },
                "updated_profile": current_profile or "Prefer concise, natural, professional English with a conversational workplace tone.",
            }

    def _generation_messages(
        self,
        *,
        source_text: str,
        profile: str,
        lessons: list[dict[str, Any]],
        previous_texts: list[str],
    ) -> list[dict[str, str]]:
        lesson_context = {
            "preference_profile": profile,
            "latest_lessons": compact_lessons(lessons),
            "avoid_repeating_these_outputs": previous_texts[-24:],
        }
        user_payload = {
            "indonesian_message": source_text,
            "lesson_context": lesson_context,
            "instructions": [
                "Before writing, inspect lesson_context.preference_profile and lesson_context.latest_lessons. If lessons exist, analyze their tone, wording, and sentence structure first.",
                "Generate 3 fresh English alternatives.",
                "Preserve intent, improve clarity, and make it natural for multinational workplace chat.",
                "Use LESSONS only to refine vocabulary, phrase choice, sentence length, and recurring wording patterns.",
                "The hard guardrail always wins over LESSONS.",
                "Do not blindly copy past outputs.",
                "Do not repeat any output listed in avoid_repeating_these_outputs.",
            ],
        }
        return [
            {"role": "system", "content": BASE_SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
        ]


def normalize_responses(result: dict[str, Any], *, source_text: str = "") -> dict[str, Any]:
    raw_items = result.get("responses") or []
    styles = ["casual-professional", "friendly-collaborative", "direct-efficient"]
    items: list[dict[str, Any]] = []
    for idx in range(3):
        raw = raw_items[idx] if idx < len(raw_items) and isinstance(raw_items[idx], dict) else {}
        text = sanitize_response_text(str(raw.get("text", "")).strip(), source_text=source_text)
        items.append({"id": idx + 1, "style": styles[idx], "text": text})
    if any(not item["text"] or is_placeholder_text(item["text"]) for item in items):
        raise RuntimeError("Model returned an incomplete response list.")
    return {"responses": items}


def is_placeholder_text(text: str) -> bool:
    cleaned = text.strip().lower()
    return cleaned in {"...", "…", ".", "-", "n/a", "text", "\"...\""} or bool(cleaned) and cleaned.count(".") == len(cleaned)


def sanitize_response_text(text: str, *, source_text: str = "") -> str:
    cleaned = re.sub(r"\s+", " ", text).strip()
    if not source_needs_greeting(source_text):
        cleaned = re.sub(r"^(hey|hi|hello)\s*[,!-]?\s+", "", cleaned, flags=re.I)

    replacements = {
        r"\bgonna\b": "going to",
        r"\bwanna\b": "want to",
        r"\bkinda\b": "somewhat",
        r"\byup\b": "yes",
        r"\byeah\b": "yes",
    }
    for pattern, replacement in replacements.items():
        cleaned = re.sub(pattern, replacement, cleaned, flags=re.I)
    cleaned = re.sub(r"!+$", ".", cleaned)
    cleaned = cleaned.strip()
    if cleaned and cleaned[0].islower():
        cleaned = cleaned[0].upper() + cleaned[1:]
    return cleaned


def source_needs_greeting(source_text: str) -> bool:
    source = source_text.strip().lower()
    return bool(re.match(r"^(halo|hello|hi|hai|hey|pagi|siang|sore|malam|dear)\b", source))


def compact_lessons(lessons: list[dict[str, Any]]) -> list[dict[str, Any]]:
    compact: list[dict[str, Any]] = []
    for lesson in lessons:
        analysis = lesson.get("analysis") if isinstance(lesson.get("analysis"), dict) else {}
        compact.append(
            {
                "style": lesson.get("style"),
                "selected_text": lesson.get("selected_text"),
                "tone": analysis.get("tone"),
                "patterns": (analysis.get("reusable_patterns") or [])[:4],
            }
        )
    return compact


def normalize_lesson(result: dict[str, Any], *, fallback_profile: str) -> dict[str, Any]:
    analysis = result.get("analysis") if isinstance(result.get("analysis"), dict) else {}
    reusable = analysis.get("reusable_patterns")
    if not isinstance(reusable, list):
        reusable = []
    normalized_analysis = {
        "tone": str(analysis.get("tone", "")).strip(),
        "wording_preference": str(analysis.get("wording_preference", "")).strip(),
        "sentence_structure": str(analysis.get("sentence_structure", "")).strip(),
        "communication_style": str(analysis.get("communication_style", "")).strip(),
        "reusable_patterns": [str(item).strip() for item in reusable if str(item).strip()][:6],
    }
    return {
        "analysis": normalized_analysis,
        "updated_profile": str(result.get("updated_profile") or fallback_profile).strip(),
    }


def quick_lesson_analysis(selected: dict[str, Any]) -> dict[str, Any]:
    text = str(selected.get("text", "")).strip()
    style = str(selected.get("style", "")).strip() or "casual-professional"
    words = re.findall(r"[A-Za-z']+", text)
    word_count = len(words)
    sentence_count = max(1, len(re.findall(r"[.!?](?:\s|$)", text)) or 1)
    reusable_patterns = extract_reusable_patterns(text)

    if style == "direct-efficient":
        tone = "short, clear, and direct"
    elif style == "friendly-collaborative":
        tone = "warm, collaborative, and still professional"
    else:
        tone = "balanced casual-professional"

    if word_count <= 12:
        structure = "very concise, usually one short sentence"
    elif sentence_count <= 1:
        structure = "single sentence with moderate detail"
    else:
        structure = "brief multi-sentence response with a clear action or context"

    if any(marker in text.lower() for marker in ["could you", "would you", "can you"]):
        wording = "Prefers natural request phrasing without stiff politeness."
    elif any(marker in text.lower() for marker in ["i'll", "i will", "let me"]):
        wording = "Prefers ownership phrasing that sounds proactive and concise."
    elif reusable_patterns:
        wording = "Prefers concise workplace phrases that are easy to copy into chat."
    else:
        wording = "Prefers concise, natural workplace English."

    return {
        "tone": tone,
        "wording_preference": wording,
        "sentence_structure": structure,
        "communication_style": "natural, competent, globally professional workplace English",
        "reusable_patterns": reusable_patterns,
        "analysis_source": "local_fast_path",
    }


def extract_reusable_patterns(text: str) -> list[str]:
    lower_text = text.lower()
    phrase_bank = [
        "just checking",
        "from my side",
        "keep you posted",
        "follow up",
        "checking with the team",
        "align on this",
        "move forward",
        "looks good",
        "works for me",
        "let me check",
        "let me confirm",
        "i'll update you",
        "i'll check",
        "could you help",
        "can you help",
        "no concerns",
        "sounds good",
    ]
    patterns: list[str] = []
    for phrase in phrase_bank:
        if phrase in lower_text:
            patterns.append(phrase)
    if not patterns:
        clean = re.sub(r"\s+", " ", text).strip()
        if clean:
            patterns.append(clean[:120])
    return patterns[:6]


def build_preference_profile(*, current_profile: str, lessons: list[dict[str, Any]]) -> str:
    if not lessons:
        return current_profile

    style_counts: dict[str, int] = {}
    patterns: list[str] = []
    word_counts: list[int] = []

    for lesson in lessons:
        style = str(lesson.get("style", "")).strip()
        if style:
            style_counts[style] = style_counts.get(style, 0) + 1
        selected_text = str(lesson.get("selected_text", "")).strip()
        if selected_text:
            word_counts.append(len(re.findall(r"[A-Za-z']+", selected_text)))
        analysis = lesson.get("analysis") if isinstance(lesson.get("analysis"), dict) else {}
        for pattern in analysis.get("reusable_patterns") or []:
            pattern = str(pattern).strip()
            if pattern and pattern.lower() not in {item.lower() for item in patterns}:
                patterns.append(pattern)

    dominant_styles = sorted(style_counts.items(), key=lambda item: (-item[1], item[0]))
    style_text = ", ".join(style for style, _ in dominant_styles[:2]) or "casual-professional"
    avg_words = sum(word_counts) / len(word_counts) if word_counts else 0
    if avg_words and avg_words <= 14:
        length_text = "short, copy-ready sentences"
    elif avg_words and avg_words <= 24:
        length_text = "concise sentences with enough context"
    else:
        length_text = "clear responses with context when needed"

    pattern_text = ", ".join(patterns[:8]) if patterns else "natural workplace phrasing"
    return (
        "Prefer concise, natural, casual-professional workplace English. "
        f"Recent selections lean toward {style_text}. "
        f"Sentence rhythm: {length_text}. "
        f"Useful phrase patterns: {pattern_text}. "
        "Lessons sharpen wording only; hard guardrails still win."
    )
