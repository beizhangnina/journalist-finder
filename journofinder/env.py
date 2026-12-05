"""Minimal environment loading: read .env once, then get() values.

Every key is optional: when one is missing, the step that needs it is skipped
instead of failing the whole run.
"""

from __future__ import annotations

import os

from dotenv import load_dotenv

_loaded = False


def load() -> None:
    global _loaded
    if not _loaded:
        load_dotenv()  # .env in the working directory
        _loaded = True


def get(key: str, default: str | None = None) -> str | None:
    load()
    return os.getenv(key, default)
