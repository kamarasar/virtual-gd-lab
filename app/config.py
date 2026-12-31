from __future__ import annotations

import os
from pathlib import Path
from dotenv import load_dotenv, set_key

BASE_DIR = Path(__file__).resolve().parent.parent
ENV_FILE = BASE_DIR / ".env"
load_dotenv(ENV_FILE)

DATA_DIR = BASE_DIR / "data"
DATABASE_PATH = Path(os.getenv("DATABASE_PATH", str(DATA_DIR / "gd_lab.db")))
RECORDINGS_DIR = Path(os.getenv("RECORDINGS_DIR", str(DATA_DIR / "recordings")))

# LiveKit settings
LIVEKIT_URL = os.getenv("LIVEKIT_URL", "ws://localhost:7880")
LIVEKIT_API_KEY = os.getenv("LIVEKIT_API_KEY", "devkey")
LIVEKIT_API_SECRET = os.getenv("LIVEKIT_API_SECRET", "secret")

# Gemini settings
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")

# App cookie signing secret (for demo login sessions)
APP_SESSION_SECRET = os.getenv("APP_SESSION_SECRET", "local-demo-secret-change-in-prod")
SESSION_COOKIE_NAME = "gd_lab_session"

# Whisper settings (local CPU int8)
WHISPER_MODEL = "base"
WHISPER_DEVICE = "cpu"
WHISPER_COMPUTE_TYPE = "int8"

# Ensure data dirs exist
DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)


AVAILABLE_GEMINI_MODELS = [
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
]


def get_gemini_config() -> tuple[str, str]:
    """Read current Gemini API key and model dynamically (never expose key to frontend)."""
    key = os.getenv("GEMINI_API_KEY", GEMINI_API_KEY).strip()
    model = os.getenv("GEMINI_MODEL", GEMINI_MODEL).strip() or "gemini-3.8-flash"
    return key, model


def get_masked_key_status() -> dict:
    key, model = get_gemini_config()
    configured = bool(key) and key != "your_gemini_api_key_here"
    hint = f"••••{key[-4:]}" if configured and len(key) >= 4 else ""
    return {
        "gemini_key_configured": configured,
        "gemini_key_hint": hint,
        "gemini_model": model,
        "available_models": AVAILABLE_GEMINI_MODELS,
        "livekit_url": os.getenv("LIVEKIT_URL", LIVEKIT_URL),
    }


def update_env_settings(gemini_model: str | None = None, gemini_api_key: str | None = None) -> dict:
    """Persist updated settings to .env and update os.environ immediately."""
    global GEMINI_MODEL, GEMINI_API_KEY
    if not ENV_FILE.exists():
        ENV_FILE.write_text("", encoding="utf-8")

    if gemini_model is not None:
        clean_model = gemini_model.strip()
        if clean_model:
            set_key(str(ENV_FILE), "GEMINI_MODEL", clean_model, quote_mode="never")
            os.environ["GEMINI_MODEL"] = clean_model
            GEMINI_MODEL = clean_model

    if gemini_api_key is not None:
        clean_key = gemini_api_key.strip()
        if clean_key:
            set_key(str(ENV_FILE), "GEMINI_API_KEY", clean_key, quote_mode="never")
            os.environ["GEMINI_API_KEY"] = clean_key
            GEMINI_API_KEY = clean_key

    return get_masked_key_status()

