#!/usr/bin/env python3
from __future__ import annotations

from dotenv import load_dotenv

from bottranslate.telegram_app import run


if __name__ == "__main__":
    load_dotenv()
    run()

