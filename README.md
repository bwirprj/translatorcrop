# TranslatorCrop

TranslatorCrop is a Telegram AI assistant that rewrites informal Indonesian workplace messages into natural English for multinational corporate environments.

It is designed for people who work across tech, product, project, operations, and business teams, and need English messages that sound clear, competent, concise, and natural in Slack, Teams, Telegram, WhatsApp, or email.

The bot does not translate word by word. It preserves intent, improves clarity, and returns three copy-ready English options with slightly different tones:

- `1` balanced casual-professional
- `2` warmer and collaborative
- `3` shorter and more direct

## Features

- Telegram bot with polling mode, no public webhook required.
- Three separate copy-ready Telegram messages per translation.
- Inline buttons to save the preferred option.
- Persistent LESSONS memory in SQLite.
- Human-readable lesson journal mirrored to JSONL.
- User allowlist support via Telegram user ID.
- OpenAI-compatible LLM client, including MiniMax-compatible configuration.
- Hardcoded communication guardrails so saved lessons can refine phrasing but cannot override the core tone.
- Systemd service file for VPS deployment.

## Guardrails

TranslatorCrop keeps these rules hardcoded in the system prompt:

- Never translate word by word.
- Never sound like Google Translate.
- Never use overly formal business English.
- Never make the user sound junior or awkward.
- Never generate slang that feels unprofessional.
- Keep responses concise unless context requires detail.
- Preserve the user's original meaning.
- Improve communication quality automatically.

Lessons only refine vocabulary, phrase preference, sentence length, and recurring wording patterns. They do not replace the default casual-professional workplace style.

## Example

Input:

```text
gw lagi cek ke tim dulu ya nanti gue update lagi
```

Output:

```text
1. Let me check with the team first, I'll update you shortly.
```

```text
2. I'll confirm with the team first and keep you posted.
```

```text
3. Checking with the team, will update you soon.
```

## Project Structure

```text
.
├── bottranslate/
│   ├── config.py          # Environment settings
│   ├── llm_client.py      # OpenAI-compatible chat client
│   ├── storage.py         # SQLite + JSONL lesson journal
│   ├── telegram_app.py    # Telegram handlers and UI
│   └── translator.py      # Prompting, guardrails, lesson logic
├── scripts/
│   └── configure_and_start.sh
├── systemd/
│   └── bottranslate.service
├── tests/
├── .env.example
├── requirements.txt
└── run_bot.py
```

## Requirements

- Python 3.11 or newer
- A Telegram bot token from BotFather
- An OpenAI-compatible chat completions API key
- Linux VPS if you want to run it continuously with systemd

## Installation

Clone the repository:

```bash
git clone https://github.com/bwirprj/translatorcrop.git
cd translatorcrop
```

Create a virtual environment:

```bash
python3 -m venv .venv
. .venv/bin/activate
```

Install dependencies:

```bash
pip install --upgrade pip
pip install -r requirements.txt
```

Create your local environment file:

```bash
cp .env.example .env
```

Edit `.env` and set the values you need:

```bash
TELEGRAM_BOT_TOKEN=
AI_API_KEY=
AI_BASE_URL=https://api.openai.com/v1
AI_MODEL=gpt-4.1-mini
ALLOWED_USER_IDS=
```

You can also use the provider-specific variables:

```bash
OPENAI_API_KEY=
OPENAI_MODEL=
```

or:

```bash
MINIMAX_API_KEY=
MINIMAX_BASE_URL=https://api.minimax.io/v1
MINIMAX_MODEL=MiniMax-M2.5
```

`ALLOWED_USER_IDS` is optional but recommended. Set it to a comma-separated list of Telegram numeric user IDs:

```bash
ALLOWED_USER_IDS=123456789,987654321
```

## Run Locally

Start the bot:

```bash
python run_bot.py
```

Then open Telegram and send a message to your bot.

Useful commands:

- `/start` or `/help` shows a short usage message.
- `/generate` regenerates alternatives for the previous source message.
- `/lessons` shows lesson count, journal path, database path, and current preference profile.
- `/reset_lessons` clears memory for the current Telegram user.

## Lessons Memory

TranslatorCrop stores memory in two places:

```text
data/bottranslate.sqlite3
lessons/journal_lessons.jsonl
```

SQLite is the source of truth used by the bot at runtime. The JSONL journal is a readable mirror so you can inspect saved preferences easily.

These runtime files are ignored by Git and should not be committed.

## Deploy on a VPS With Systemd

Copy the project to your VPS and install dependencies:

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
cp .env.example .env
```

Fill in `.env`, then install the systemd service:

```bash
sudo cp systemd/bottranslate.service /etc/systemd/system/bottranslate.service
sudo systemctl daemon-reload
sudo systemctl enable --now bottranslate.service
```

Check status:

```bash
systemctl status bottranslate.service
```

Follow logs:

```bash
journalctl -u bottranslate.service -f
```

Restart after changes:

```bash
sudo systemctl restart bottranslate.service
```

The helper script can also configure and start the service interactively:

```bash
./scripts/configure_and_start.sh
```

## Environment Variables

| Variable | Required | Description |
| --- | --- | --- |
| `TELEGRAM_BOT_TOKEN` | Yes | Telegram bot token from BotFather. |
| `AI_API_KEY` | Optional | Generic OpenAI-compatible API key. |
| `AI_BASE_URL` | Optional | Generic OpenAI-compatible base URL. |
| `AI_MODEL` | Optional | Generic model name. |
| `OPENAI_API_KEY` | Optional | OpenAI API key. |
| `OPENAI_MODEL` | Optional | OpenAI model name. |
| `MINIMAX_API_KEY` | Optional | MiniMax API key. |
| `MINIMAX_BASE_URL` | Optional | MiniMax OpenAI-compatible base URL. |
| `MINIMAX_MODEL` | Optional | MiniMax model name. |
| `ALLOWED_USER_IDS` | Optional | Comma-separated Telegram user IDs allowed to use the bot. |
| `DATABASE_PATH` | Optional | SQLite database path. |
| `LESSONS_JOURNAL_PATH` | Optional | JSONL lesson journal path. |
| `REQUEST_TIMEOUT_SECONDS` | Optional | HTTP timeout for LLM requests. |
| `AI_TEMPERATURE` | Optional | Model temperature. |
| `AI_TOP_P` | Optional | Model top-p. |
| `AI_REASONING_SPLIT` | Optional | Enables MiniMax reasoning split mode when needed. |
| `MAX_LESSONS_IN_PROMPT` | Optional | Number of recent lessons included in prompt context. |

At least one API key source must be set:

- `AI_API_KEY`
- `OPENAI_API_KEY`
- `MINIMAX_API_KEY`

## Security Notes

- `.env` is ignored by Git.
- `.env.example` contains placeholders only and no real keys.
- Runtime files in `data/` and `lessons/` are ignored.
- Use `ALLOWED_USER_IDS` to restrict access to trusted Telegram users.
- Do not paste production tokens into README, issues, commits, or logs.

## Development

Install runtime dependencies:

```bash
pip install -r requirements.txt
```

Optional test dependency:

```bash
pip install -r requirements-dev.txt
```

Run syntax checks:

```bash
python -m compileall bottranslate run_bot.py tests
```

Run tests:

```bash
python -m pytest tests -q
```

## License

MIT
