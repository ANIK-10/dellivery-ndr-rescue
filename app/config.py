"""All settings come from the environment, so nothing secret lives in the repo."""
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
IST = timezone(timedelta(hours=5, minutes=30), "IST")  # India has no DST


def _flag(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in ("1", "true", "yes", "on")


class Settings:
    def __init__(self) -> None:
        self.tms_base_url = os.getenv("TMS_BASE_URL", "https://d2fx6o52qv8n2b.cloudfront.net").rstrip("/")
        self.tms_api_key = os.getenv("TMS_API_KEY", "")
        # The TMS allows 30/min. We stay under it, because the desk and the courier app share the TMS.
        self.tms_rate_per_min = int(os.getenv("TMS_RATE_PER_MIN", "28"))
        # Background work (polling, sweeps) may only use part of the budget, so customers never wait for it.
        self.tms_background_per_min = int(os.getenv("TMS_BACKGROUND_PER_MIN", "12"))
        self.tms_deadline_s = float(os.getenv("TMS_DEADLINE_S", "50"))
        # Serverless hosts (Vercel) have no lasting disk and no always-on process: data goes to a hosted libSQL
        # database (Turso) and background work runs in /api/cron/tick instead of in a loop.
        self.serverless = _flag("SERVERLESS") or os.getenv("VERCEL") == "1"
        self.db_url = os.getenv("TURSO_DATABASE_URL") or os.getenv("LIBSQL_URL") or ""
        self.db_token = os.getenv("TURSO_AUTH_TOKEN") or os.getenv("LIBSQL_AUTH_TOKEN") or ""
        self.db_path = os.getenv("DB_PATH") or ("/tmp/ndr.db" if self.serverless else str(ROOT / "data" / "ndr.db"))
        # Proves a scheduler (Vercel Cron, the GitHub Action) may run the background tick.
        self.cron_secret = os.getenv("CRON_SECRET", "")
        self.eval_hooks = _flag("ENABLE_EVAL_HOOKS")
        self.demo_mode = _flag("DEMO_MODE")
        self.ops_password = os.getenv("OPS_PASSWORD", "")
        # Anyone who can open the desk may create an account, without the team access code. Off by default.
        self.open_signup = _flag("OPEN_SIGNUP")
        self.session_secret = os.getenv("SESSION_SECRET", "") or os.urandom(32).hex()
        # Optional outgoing mail for password reset links. Without it the link is written to the server log.
        self.smtp_host = os.getenv("SMTP_HOST", "")
        self.smtp_port = int(os.getenv("SMTP_PORT", "587"))
        self.smtp_user = os.getenv("SMTP_USER", "")
        self.smtp_password = os.getenv("SMTP_PASSWORD", "")
        self.mail_from = os.getenv("MAIL_FROM", "") or self.smtp_user
        vercel = os.getenv("VERCEL_PROJECT_PRODUCTION_URL", "")
        self.public_url = (os.getenv("PUBLIC_URL") or os.getenv("RENDER_EXTERNAL_URL") or (f"https://{vercel}" if vercel else "")).rstrip("/")
        self.poll_enabled = _flag("ENABLE_POLLER")
        self.poll_interval_s = int(os.getenv("POLL_INTERVAL_S", "60"))
        # Cap on NEW outbound conversations per poll, so a backlog does not become a blast.
        self.max_new_per_poll = int(os.getenv("MAX_NEW_PER_POLL", "25"))
        self.reminder_after_min = float(os.getenv("REMINDER_AFTER_MIN", "45"))
        self.handoff_after_min = float(os.getenv("HANDOFF_AFTER_MIN", "60"))
        # Quiet hours in IST: no first message, reminder or call we start ourselves. "off" turns them off.
        self.quiet_hours = os.getenv("QUIET_HOURS", "21:00-09:00")
        self.llm_enabled = not _flag("LLM_DISABLED") and bool(os.getenv("ANTHROPIC_API_KEY"))
        self.llm_model = os.getenv("LLM_MODEL", "claude-opus-5-6")
        # Cost assumptions. Override with the real contract rates.
        self.llm_usd_in = float(os.getenv("LLM_USD_PER_MTOK_IN", "4"))
        self.llm_usd_out = float(os.getenv("LLM_USD_PER_MTOK_OUT", "20"))
        self.usd_inr = float(os.getenv("USD_INR", "90"))
        self.wa_template_inr = float(os.getenv("WA_TEMPLATE_INR", "0.15"))


settings = Settings()


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def now_ist() -> datetime:
    return datetime.now(IST)


def _load_brands() -> dict:
    return json.loads((ROOT / "config" / "brands.json").read_text(encoding="utf-8"))


BRANDS = _load_brands()


def brand_config(brand: str) -> dict:
    return {**BRANDS["default"], **BRANDS["brands"].get(brand, {})}


__all__ = ["settings", "brand_config", "now_utc", "now_ist", "IST", "ROOT", "timedelta"]
