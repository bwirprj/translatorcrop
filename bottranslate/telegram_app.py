from __future__ import annotations

import json
import logging
import re
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatAction
from telegram.error import TelegramError
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters

from .config import Settings
from .storage import LessonStore
from .translator import TranslatorService


logger = logging.getLogger(__name__)

REGENERATE_WORDS = {"/generate", "regenerate", "alternative", "another version"}


def json_text(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2)


def response_text(payload: dict[str, Any]) -> str:
    if "responses" in payload:
        return "\n\n".join(format_option(item) for item in payload["responses"] if item.get("text"))
    if payload.get("error") == "no_previous_message":
        return "Belum ada message sebelumnya untuk digenerate ulang."
    if payload.get("error") == "no_previous_generation":
        return "Belum ada pilihan yang bisa disimpan."
    if payload.get("error") == "selection_not_found":
        return "Pilihan itu tidak tersedia. Pilih 1, 2, atau 3 dari hasil terakhir."
    if payload.get("error") == "unauthorized":
        return "Unauthorized."
    if payload.get("saved"):
        return "Oke, noted. Saved to lessons."
    return "Something went wrong. Please try again."


def format_option(item: dict[str, Any]) -> str:
    option_id = int(item.get("id", 0))
    return f"{option_id}. {str(item.get('text', '')).strip()}"


def option_keyboard(option_id: int, *, include_regenerate: bool = False) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(f"Save option {option_id}", callback_data=f"select:{option_id}")]]
    if include_regenerate:
        rows.append([InlineKeyboardButton("Regenerate", callback_data="regenerate")])
    return InlineKeyboardMarkup(rows)


def is_regenerate_command(text: str) -> bool:
    value = text.strip().lower()
    if value in REGENERATE_WORDS:
        return True
    if re.fullmatch(r"/generate(?:\s+\d+)?", value):
        return True
    return False


def is_selection(text: str) -> int | None:
    value = text.strip()
    return int(value) if value in {"1", "2", "3"} else None


async def safe_answer_callback(query: Any, text: str, *, show_alert: bool = False) -> None:
    try:
        await query.answer(text, show_alert=show_alert)
    except TelegramError as exc:
        logger.warning("Could not answer callback query: %s", exc)


class BotApp:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.store = LessonStore(settings.database_path, settings.lessons_journal_path)
        self.translator = TranslatorService(settings, self.store)

    def build(self) -> Application:
        app = Application.builder().token(self.settings.telegram_token).build()
        app.add_handler(CommandHandler("start", self.start))
        app.add_handler(CommandHandler("help", self.start))
        app.add_handler(CommandHandler("generate", self.generate_command))
        app.add_handler(CommandHandler("lessons", self.lessons))
        app.add_handler(CommandHandler("reset_lessons", self.reset_lessons))
        app.add_handler(CallbackQueryHandler(self.callback))
        app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, self.message))
        app.add_error_handler(self.error_handler)
        return app

    def allowed(self, user_id: int) -> bool:
        return not self.settings.allowed_user_ids or user_id in self.settings.allowed_user_ids

    async def start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user_id = update.effective_user.id if update.effective_user else 0
        if not self.allowed(user_id):
            await update.effective_message.reply_text(response_text({"error": "unauthorized"}))
            return
        await update.effective_message.reply_text(
            "Ready. Send an Indonesian work message. I’ll send 3 separate copy-ready options; tap Save option 1/2/3 to add your preference to lessons."
        )

    async def lessons(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user_id = update.effective_user.id if update.effective_user else 0
        if not self.allowed(user_id):
            await update.effective_message.reply_text(response_text({"error": "unauthorized"}))
            return
        profile = self.store.get_profile(user_id) or "-"
        await update.effective_message.reply_text(
            f"Lessons: {self.store.lesson_count(user_id)}\n"
            f"Journal: {self.settings.lessons_journal_path}\n"
            f"Database: {self.settings.database_path}\n"
            f"Profile: {profile}"
        )

    async def reset_lessons(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user_id = update.effective_user.id if update.effective_user else 0
        if not self.allowed(user_id):
            await update.effective_message.reply_text(response_text({"error": "unauthorized"}))
            return
        self.store.reset_user(user_id)
        await update.effective_message.reply_text("Lessons reset.")

    async def generate_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.regenerate(update, context)

    async def message(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user_id = update.effective_user.id if update.effective_user else 0
        message = update.effective_message
        text = (message.text or "").strip()
        if not self.allowed(user_id):
            await message.reply_text(response_text({"error": "unauthorized"}))
            return
        selected_id = is_selection(text)
        if selected_id:
            await self.select_by_text(update, context, selected_id)
            return
        if is_regenerate_command(text):
            await self.regenerate(update, context)
            return

        await message.chat.send_action(ChatAction.TYPING)
        result = await self.translator.generate(user_id=user_id, source_text=text)
        await self.send_generated_responses(message, result)

    async def regenerate(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user_id = update.effective_user.id if update.effective_user else 0
        message = update.effective_message
        if not self.allowed(user_id):
            await message.reply_text(response_text({"error": "unauthorized"}))
            return
        await message.chat.send_action(ChatAction.TYPING)
        result = await self.translator.regenerate(user_id=user_id)
        await self.send_generated_responses(message, result)

    async def select_by_text(self, update: Update, context: ContextTypes.DEFAULT_TYPE, selected_id: int) -> None:
        user_id = update.effective_user.id if update.effective_user else 0
        message = update.effective_message
        if not self.allowed(user_id):
            await message.reply_text(response_text({"error": "unauthorized"}))
            return
        result = await self.translator.record_selection(user_id=user_id, selected_id=selected_id)
        await message.reply_text(response_text(result))

    async def callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        if not query:
            return
        user_id = query.from_user.id if query.from_user else 0
        if not self.allowed(user_id):
            await safe_answer_callback(query, "Unauthorized", show_alert=True)
            return

        data = query.data or ""
        if data.startswith("select:"):
            selected_id = int(data.split(":", 1)[1])
            await safe_answer_callback(query, "Preference saved")
            result = await self.translator.record_selection(user_id=user_id, selected_id=selected_id)
            await query.message.reply_text(response_text(result))
            return
        if data == "regenerate":
            await safe_answer_callback(query, "Generating")
            await query.message.chat.send_action(ChatAction.TYPING)
            result = await self.translator.regenerate(user_id=user_id)
            await self.send_generated_responses(query.message, result)

    async def send_generated_responses(self, message: Any, result: dict[str, Any]) -> None:
        responses = result.get("responses")
        if not responses:
            await message.reply_text(response_text(result))
            return
        for idx, item in enumerate(responses):
            option_id = int(item.get("id", idx + 1))
            await message.reply_text(
                format_option(item),
                reply_markup=option_keyboard(option_id, include_regenerate=idx == len(responses) - 1),
            )

    async def error_handler(self, update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
        logger.exception("Unhandled Telegram error", exc_info=context.error)
        if isinstance(update, Update) and update.effective_message:
            await update.effective_message.reply_text("Something went wrong. Please try again.")


def run() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = Settings.from_env()
    settings.validate()
    app = BotApp(settings).build()
    app.run_polling(allowed_updates=Update.ALL_TYPES)
