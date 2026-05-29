#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

if [ ! -f .env ]; then
  install -m 600 .env.example .env
fi

read -r -s -p "Telegram bot token: " TELEGRAM_BOT_TOKEN
printf "\n"
read -r -p "Allowed Telegram user IDs, comma-separated (optional): " ALLOWED_USER_IDS

export TELEGRAM_BOT_TOKEN
export ALLOWED_USER_IDS

python3 - <<'PY'
import os
from pathlib import Path

env_path = Path(".env")
updates = {
    "TELEGRAM_BOT_TOKEN": os.environ["TELEGRAM_BOT_TOKEN"].strip(),
    "ALLOWED_USER_IDS": os.environ.get("ALLOWED_USER_IDS", "").strip(),
}

lines = env_path.read_text(encoding="utf-8").splitlines()
seen = set()
new_lines = []

for line in lines:
    if "=" not in line or line.lstrip().startswith("#"):
        new_lines.append(line)
        continue
    key = line.split("=", 1)[0].strip()
    if key in updates:
        new_lines.append(f"{key}={updates[key]}")
        seen.add(key)
    else:
        new_lines.append(line)

for key, value in updates.items():
    if key not in seen:
        new_lines.append(f"{key}={value}")

env_path.write_text("\n".join(new_lines).rstrip() + "\n", encoding="utf-8")
env_path.chmod(0o600)
PY

sudo systemctl daemon-reload
sudo systemctl enable --now bottranslate.service
sudo systemctl --no-pager --full status bottranslate.service

