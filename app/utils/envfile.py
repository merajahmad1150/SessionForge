"""
envfile.py
-----------
Tiny .env loader (no extra package). Reads KEY=VALUE lines from the project's
.env file into os.environ without overriding variables that are already set.

SessionForge needs no secrets today. The loader exists so any future key
(for example an API key) lives in .env, which is git-ignored, never in code.
"""

import logging
import os
from pathlib import Path

logger = logging.getLogger("envfile")
APP_DIR = Path(__file__).resolve().parent.parent.parent


def load_env(path: Path = None) -> int:
    path = path or (APP_DIR / ".env")
    if not path.is_file():
        return 0
    loaded = 0
    for number, raw in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            logger.warning(".env line %d ignored (no '=')", number)
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value
            loaded += 1
    logger.info(".env loaded: %d variable(s) set (values are never logged).", loaded)
    return loaded
