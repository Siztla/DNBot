import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")


def _clean(value: str) -> str:
    value = (value or "").strip().strip("\"'").strip()
    return "".join(ch for ch in value if ch.isprintable() and not ch.isspace())


def _path(value: str, default: str) -> str:
    raw = (value or default).strip() or default
    path = Path(raw)
    if not path.is_absolute():
        path = ROOT / path
    return str(path)


def _ids(value: str) -> set[int]:
    return {int(part.strip()) for part in (value or "").split(",") if part.strip().lstrip("-").isdigit()}


def _optional_int(value: str) -> int | None:
    raw = (value or "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


BOT_TOKEN = _clean(os.getenv("BOT_TOKEN", ""))
MANAGER_IDS = _ids(os.getenv("MANAGER_IDS", ""))
EMPLOYEE_IDS = _ids(os.getenv("EMPLOYEE_IDS", ""))
WORK_CHAT_ID = _optional_int(os.getenv("WORK_CHAT_ID", ""))
DB_PATH = _path(os.getenv("DB_PATH", ""), "data/bot.sqlite")
INBOX_DIR = _path(os.getenv("INBOX_DIR", ""), "data/originals")
SHEET_ID = os.getenv("GOOGLE_SHEETS_ID", "").strip()
GOOGLE_SA_FILE = _path(os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE", ""), "secrets/service-account.json")
DRIVE_FOLDER_ID = os.getenv("GOOGLE_DRIVE_FOLDER_ID", "").strip()
LLM_API_KEY = os.getenv("LLM_API_KEY", "").strip()
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.openai.com/v1").strip().rstrip("/")
LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4.1-mini").strip()
REPORT_HOUR = int(os.getenv("REPORT_HOUR", "9") or "9")
TIMEZONE = os.getenv("TIMEZONE", "Europe/Moscow").strip() or "Europe/Moscow"
SHEETS_WEBHOOK_URL = os.getenv("SHEETS_WEBHOOK_URL", "").strip() or (
    "https://script.google.com/macros/s/"
    "AKfycbx6WaKa25R_EySZAvuOZUx8EWn2kOrOle0Ew9mbn0fupvxlSRM2HeuNn0s1vRlMGnleGQ/exec"
)
SHEETS_WEBHOOK_SECRET = os.getenv("SHEETS_WEBHOOK_SECRET", "").strip()


def masked_token() -> str:
    if not BOT_TOKEN:
        return "<пусто>"
    bot_id, _, secret = BOT_TOKEN.partition(":")
    tail = secret[-4:] if len(secret) >= 4 else "?"
    return f"{bot_id}:…{tail} (длина {len(BOT_TOKEN)})"


def sheets_configured() -> bool:
    return bool(SHEET_ID and Path(GOOGLE_SA_FILE).is_file())


def drive_configured() -> bool:
    return bool(DRIVE_FOLDER_ID and Path(GOOGLE_SA_FILE).is_file())
