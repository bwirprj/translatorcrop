from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class UserState:
    user_id: int
    last_source_text: str
    last_responses: list[dict[str, Any]]
    previous_texts: list[str]
    updated_at: str


class LessonStore:
    def __init__(self, database_path: Path, lessons_journal_path: Path | None = None):
        self.database_path = database_path
        self.lessons_journal_path = lessons_journal_path
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_db()
        self.sync_journal_from_db_if_missing()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.database_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def init_db(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                PRAGMA journal_mode=WAL;

                CREATE TABLE IF NOT EXISTS user_state (
                    user_id INTEGER PRIMARY KEY,
                    last_source_text TEXT NOT NULL DEFAULT '',
                    last_responses_json TEXT NOT NULL DEFAULT '[]',
                    previous_texts_json TEXT NOT NULL DEFAULT '[]',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS lessons (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    source_text TEXT NOT NULL,
                    selected_id INTEGER NOT NULL,
                    style TEXT NOT NULL,
                    selected_text TEXT NOT NULL,
                    analysis_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS preference_profiles (
                    user_id INTEGER PRIMARY KEY,
                    profile_text TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );
                """
            )

    def get_state(self, user_id: int) -> UserState | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM user_state WHERE user_id = ?", (user_id,)).fetchone()
        if not row:
            return None
        return UserState(
            user_id=int(row["user_id"]),
            last_source_text=row["last_source_text"],
            last_responses=json.loads(row["last_responses_json"] or "[]"),
            previous_texts=json.loads(row["previous_texts_json"] or "[]"),
            updated_at=row["updated_at"],
        )

    def save_generation(self, user_id: int, source_text: str, responses: list[dict[str, Any]], previous_texts: list[str]) -> None:
        now = utc_now()
        response_texts = [str(item.get("text", "")) for item in responses if item.get("text")]
        merged_previous = list(dict.fromkeys([*previous_texts, *response_texts]))[-48:]
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO user_state(user_id, last_source_text, last_responses_json, previous_texts_json, updated_at)
                VALUES(?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    last_source_text = excluded.last_source_text,
                    last_responses_json = excluded.last_responses_json,
                    previous_texts_json = excluded.previous_texts_json,
                    updated_at = excluded.updated_at
                """,
                (
                    user_id,
                    source_text,
                    json.dumps(responses, ensure_ascii=False),
                    json.dumps(merged_previous, ensure_ascii=False),
                    now,
                ),
            )

    def add_lesson(
        self,
        *,
        user_id: int,
        source_text: str,
        selected_id: int,
        style: str,
        selected_text: str,
        analysis: dict[str, Any],
    ) -> None:
        created_at = utc_now()
        row = {
            "created_at": created_at,
            "user_id": user_id,
            "source_text": source_text,
            "selected_id": selected_id,
            "style": style,
            "selected_text": selected_text,
            "analysis": analysis,
        }
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO lessons(user_id, source_text, selected_id, style, selected_text, analysis_json, created_at)
                VALUES(?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    user_id,
                    source_text,
                    selected_id,
                    style,
                    selected_text,
                    json.dumps(analysis, ensure_ascii=False),
                    created_at,
                ),
            )
        self.append_journal(row)

    def latest_lessons(self, user_id: int, limit: int) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT source_text, selected_id, style, selected_text, analysis_json, created_at
                FROM lessons
                WHERE user_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (user_id, limit),
            ).fetchall()
        lessons: list[dict[str, Any]] = []
        for row in rows:
            try:
                analysis = json.loads(row["analysis_json"] or "{}")
            except json.JSONDecodeError:
                analysis = {}
            lessons.append(
                {
                    "source_text": row["source_text"],
                    "selected_id": row["selected_id"],
                    "style": row["style"],
                    "selected_text": row["selected_text"],
                    "analysis": analysis,
                    "created_at": row["created_at"],
                }
            )
        return lessons

    def lesson_count(self, user_id: int) -> int:
        with self.connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS count FROM lessons WHERE user_id = ?", (user_id,)).fetchone()
        return int(row["count"] if row else 0)

    def get_profile(self, user_id: int) -> str:
        with self.connect() as conn:
            row = conn.execute("SELECT profile_text FROM preference_profiles WHERE user_id = ?", (user_id,)).fetchone()
        return str(row["profile_text"] if row else "")

    def save_profile(self, user_id: int, profile_text: str) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO preference_profiles(user_id, profile_text, updated_at)
                VALUES(?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    profile_text = excluded.profile_text,
                    updated_at = excluded.updated_at
                """,
                (user_id, profile_text.strip(), utc_now()),
            )

    def reset_user(self, user_id: int) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM lessons WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM preference_profiles WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM user_state WHERE user_id = ?", (user_id,))
        self.rewrite_journal_from_db()

    def append_journal(self, lesson: dict[str, Any]) -> None:
        if not self.lessons_journal_path:
            return
        self.lessons_journal_path.parent.mkdir(parents=True, exist_ok=True)
        with self.lessons_journal_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(lesson, ensure_ascii=False, separators=(",", ":")) + "\n")

    def sync_journal_from_db_if_missing(self) -> None:
        if not self.lessons_journal_path or self.lessons_journal_path.exists():
            return
        self.rewrite_journal_from_db()

    def rewrite_journal_from_db(self) -> None:
        if not self.lessons_journal_path:
            return
        self.lessons_journal_path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT user_id, source_text, selected_id, style, selected_text, analysis_json, created_at
                FROM lessons
                ORDER BY id ASC
                """
            ).fetchall()

        with self.lessons_journal_path.open("w", encoding="utf-8") as handle:
            for row in rows:
                try:
                    analysis = json.loads(row["analysis_json"] or "{}")
                except json.JSONDecodeError:
                    analysis = {}
                lesson = {
                    "created_at": row["created_at"],
                    "user_id": int(row["user_id"]),
                    "source_text": row["source_text"],
                    "selected_id": int(row["selected_id"]),
                    "style": row["style"],
                    "selected_text": row["selected_text"],
                    "analysis": analysis,
                }
                handle.write(json.dumps(lesson, ensure_ascii=False, separators=(",", ":")) + "\n")
