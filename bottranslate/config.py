from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _csv_ints(value: str) -> frozenset[int]:
    ids: set[int] = set()
    for raw in value.split(","):
        raw = raw.strip()
        if not raw:
            continue
        ids.add(int(raw))
    return frozenset(ids)


def _bool_env(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


@dataclass(frozen=True)
class Settings:
    telegram_token: str
    api_key: str
    base_url: str
    model: str
    database_path: Path
    lessons_journal_path: Path
    allowed_user_ids: frozenset[int]
    request_timeout_seconds: float
    temperature: float
    top_p: float
    max_lessons_in_prompt: int
    reasoning_split: bool

    @classmethod
    def from_env(cls) -> "Settings":
        telegram_token = os.getenv("TELEGRAM_BOT_TOKEN") or os.getenv("BOT_TOKEN") or ""

        minimax_key = os.getenv("MINIMAX_API_KEY", "")
        openai_key = os.getenv("OPENAI_API_KEY", "")
        api_key = os.getenv("AI_API_KEY") or openai_key or minimax_key

        base_url = os.getenv("AI_BASE_URL") or os.getenv("OPENAI_BASE_URL")
        if not base_url:
            base_url = os.getenv("MINIMAX_BASE_URL") if minimax_key and not openai_key else "https://api.openai.com/v1"
        base_url = (base_url or "https://api.openai.com/v1").rstrip("/")

        model = (
            os.getenv("AI_MODEL")
            or os.getenv("OPENAI_MODEL")
            or (os.getenv("MINIMAX_MODEL") if minimax_key and not openai_key else "")
            or "gpt-4.1-mini"
        )

        db_path = Path(os.getenv("DATABASE_PATH", "data/bottranslate.sqlite3"))
        lessons_journal_path = Path(os.getenv("LESSONS_JOURNAL_PATH", "lessons/journal_lessons.jsonl"))
        allowed = _csv_ints(os.getenv("ALLOWED_USER_IDS", ""))

        return cls(
            telegram_token=telegram_token,
            api_key=api_key,
            base_url=base_url,
            model=model,
            database_path=db_path,
            lessons_journal_path=lessons_journal_path,
            allowed_user_ids=allowed,
            request_timeout_seconds=float(os.getenv("REQUEST_TIMEOUT_SECONDS", "45")),
            temperature=float(os.getenv("AI_TEMPERATURE", "0.65")),
            top_p=float(os.getenv("AI_TOP_P", "0.95")),
            max_lessons_in_prompt=int(os.getenv("MAX_LESSONS_IN_PROMPT", "6")),
            reasoning_split=_bool_env("AI_REASONING_SPLIT", "minimax" in base_url),
        )

    def validate(self) -> None:
        missing = []
        if not self.telegram_token:
            missing.append("TELEGRAM_BOT_TOKEN")
        if not self.api_key:
            missing.append("AI_API_KEY or OPENAI_API_KEY or MINIMAX_API_KEY")
        if missing:
            raise RuntimeError("Missing required environment variable(s): " + ", ".join(missing))
