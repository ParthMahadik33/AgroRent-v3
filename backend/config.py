import os
import secrets
from pathlib import Path
from dotenv import load_dotenv

_ENV_PATH = Path(__file__).resolve().parent.parent / ".env"
# Load from project-root `.env` deterministically (fixes CWD / interpreter differences).
load_dotenv(dotenv_path=_ENV_PATH, override=True)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND_DIR = os.path.join(BASE_DIR, "frontend")
TEMPLATES_DIR = os.path.join(FRONTEND_DIR, "templates")
STATIC_DIR = os.path.join(FRONTEND_DIR, "static")
ASSETS_DIR = os.path.join(FRONTEND_DIR, "assets")
I18N_DIR = os.path.join(BASE_DIR, "backend", "i18n")

# Persistent storage paths:
# Locally (DATA_DIR unset), paths resolve to <repo_root>/agrorent.db, <repo_root>/contracts,
# and <repo_root>/frontend/static/uploads. On Render, set DATA_DIR=/var/data (Persistent Disk).
DATA_DIR = (os.environ.get("DATA_DIR") or "").strip() or None
DATABASE_PATH = (os.environ.get("DATABASE_PATH") or "").strip() or os.path.join(
    DATA_DIR or BASE_DIR, "agrorent.db"
)
CONTRACTS_DIR = (os.environ.get("CONTRACTS_DIR") or "").strip() or os.path.join(
    DATA_DIR or BASE_DIR, "contracts"
)
UPLOADS_DIR = (os.environ.get("UPLOADS_DIR") or "").strip() or (
    os.path.join(DATA_DIR, "uploads") if DATA_DIR else os.path.join(STATIC_DIR, "uploads")
)


def resolve_upload_path(relative_path: str) -> str:
    """
    Resolve a DB-stored upload path (e.g. 'uploads/main_1_123.jpg') to an absolute path,
    supporting both Render Persistent Disk (UPLOADS_DIR) and local frontend/static/uploads.
    """
    clean = (relative_path or "").replace("\\", "/").lstrip("/")
    if clean.startswith("uploads/"):
        candidate = os.path.join(UPLOADS_DIR, clean[len("uploads/"):])
        if os.path.exists(candidate):
            return candidate
        fallback = os.path.join(STATIC_DIR, clean)
        if os.path.exists(fallback):
            return fallback
        return candidate
    return os.path.join(STATIC_DIR, clean)


def _load_or_create_secret_key() -> str:
    env_secret = (os.environ.get("FLASK_SECRET_KEY") or "").strip()
    if env_secret:
        return env_secret
    if os.environ.get("RENDER") or os.environ.get("FLASK_ENV") == "production":
        raise RuntimeError(
            "FLASK_SECRET_KEY environment variable must be set in production."
        )
    # Local development / test fallback: persist a stable secret in a gitignored file
    # instead of calling os.urandom() on every restart or worker spawn.
    dev_secret_path = Path(BASE_DIR) / ".dev_secret_key"
    try:
        if dev_secret_path.exists():
            stored = dev_secret_path.read_text(encoding="utf-8").strip()
            if stored:
                return stored
        generated = secrets.token_hex(32)
        dev_secret_path.write_text(generated, encoding="utf-8")
        return generated
    except OSError:
        return "dev-fallback-secret-key-set-FLASK_SECRET_KEY"


SECRET_KEY = _load_or_create_secret_key()
FLASK_DEBUG = os.environ.get("FLASK_DEBUG", "0").strip().lower() in ("1", "true", "yes")

BASE_URL = (os.environ.get("BASE_URL") or "https://agrorent-v3.onrender.com").strip().rstrip("/")
_raw_cors = (os.environ.get("CORS_ORIGINS") or "").strip()
CORS_ORIGINS = (
    [o.strip().rstrip("/") for o in _raw_cors.split(",") if o.strip()]
    if _raw_cors
    else [BASE_URL, "http://localhost:5000", "http://127.0.0.1:5000"]
)

GEMINI_API_KEY = (os.environ.get("GEMINI_API_KEY") or "").strip() or None
OPENAI_API_KEY = (os.environ.get("OPENAI_API_KEY") or "").strip() or None
GROQ_API_KEY = (os.environ.get("GROQ_API_KEY") or "").strip() or None
GOOGLE_MAPS_API_KEY = (os.environ.get("GOOGLE_MAPS_API_KEY") or "").strip() or None
RECOVERAI_LLM_PROVIDER = (os.environ.get("RECOVERAI_LLM_PROVIDER") or "").strip() or None
RAZORPAY_KEY_ID = (os.environ.get("RAZORPAY_KEY_ID") or "").strip() or None
RAZORPAY_KEY_SECRET = (os.environ.get("RAZORPAY_KEY_SECRET") or "").strip() or None
RAZORPAY_WEBHOOK_SECRET = (os.environ.get("RAZORPAY_WEBHOOK_SECRET") or "").strip() or None
TWILIO_ACCOUNT_SID = (os.environ.get("TWILIO_ACCOUNT_SID") or "").strip() or None
TWILIO_AUTH_TOKEN = (os.environ.get("TWILIO_AUTH_TOKEN") or "").strip() or None
TWILIO_WHATSAPP_FROM = (os.environ.get("TWILIO_WHATSAPP_FROM") or "").strip() or None
TWILIO_VALIDATE_SIGNATURE = (
    os.environ.get("TWILIO_VALIDATE_SIGNATURE", "1").strip().lower() not in ("0", "false", "no")
)
REDIS_URL = (os.environ.get("REDIS_URL") or "").strip() or None
WHATSAPP_SESSION_TTL_SECONDS = int(os.environ.get("WHATSAPP_SESSION_TTL_SECONDS", "3600"))

RECOVERAI_ALLOWED_ROLES = {"admin", "merchant"}
_raw_admins = (os.environ.get("RECOVERAI_ADMIN_EMAILS") or "").strip()
RECOVERAI_ADMIN_EMAILS = {e.strip().lower() for e in _raw_admins.split(",") if e.strip()}

ALLOWED_IMAGE_EXTENSIONS = {"jpg", "jpeg", "png", "webp", "gif"}
MAX_UPLOAD_CONTENT_LENGTH = 10 * 1024 * 1024  # 10 MB

SUPPORTED_LANGUAGES = ["en", "hi", "mr"]
LANGUAGE_NAMES = {
    "en": "English",
    "hi": "हिन्दी",
    "mr": "मराठी",
}
DEFAULT_LOCALE = "en"
MECHANIC_SPECIALIZATIONS = [
    "Tractor", "Harvester", "Pump", "Sprayer", "Tiller", "General Farm Machinery",
]
MECHANIC_REQUEST_STATUSES = ["Pending", "Accepted", "Completed"]
