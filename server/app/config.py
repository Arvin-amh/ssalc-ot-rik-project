"""Settings come from environment variables; see server/.env.example."""
import os
import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Config:
    secret: str
    invite_code: str
    public_url: str = "http://localhost:8000"
    data_dir: Path = Path("data")
    telegram_token: str = ""
    telegram_api_url: str = "https://api.telegram.org"
    outbound_proxy: str = ""
    chromium_path: str = ""
    max_sessions: int = 6

    @property
    def secure(self) -> bool:
        return self.public_url.startswith("https://")


def load() -> Config:
    secret = os.environ.get("APP_SECRET", "")
    invite_code = os.environ.get("INVITE_CODE", "")
    if len(secret) < 32:
        raise SystemExit("APP_SECRET must be at least 32 characters. Create one with: openssl rand -hex 32")
    if len(invite_code) < 8:
        raise SystemExit("INVITE_CODE must be at least 8 characters. New people need it to sign up.")
    telegram_token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    if telegram_token and not re.fullmatch(r"\d+:[\w-]{30,}", telegram_token):
        raise SystemExit("TELEGRAM_BOT_TOKEN is not a valid token. Copy it again from @BotFather.")
    telegram_api_url = (os.environ.get("TELEGRAM_API_URL") or Config.telegram_api_url).rstrip("/")
    if not telegram_api_url.startswith("https://"):
        raise SystemExit("TELEGRAM_API_URL must start with https://, because the bot token is part of every request.")
    return Config(
        secret=secret,
        invite_code=invite_code,
        public_url=os.environ.get("PUBLIC_URL", "http://localhost:8000").rstrip("/"),
        data_dir=Path(os.environ.get("DATA_DIR", "data")),
        telegram_token=telegram_token,
        telegram_api_url=telegram_api_url,
        outbound_proxy=os.environ.get("OUTBOUND_PROXY", ""),
        chromium_path=os.environ.get("CHROMIUM_PATH", ""),
        max_sessions=int(os.environ.get("MAX_SESSIONS", "6")),
    )
