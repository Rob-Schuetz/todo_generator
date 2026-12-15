"""Settings, read from the project's .env file and the environment."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def load_env(path: Path) -> None:
    """Minimal .env loader: KEY=VALUE lines; existing environment wins."""
    if not path.exists():
        return
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key.strip(), value)


def _bool(name: str, default: bool = False) -> bool:
    v = os.environ.get(name)
    if v is None or v == "":
        return default
    return v.strip().lower() in {"1", "true", "yes", "on"}


def _list(name: str) -> list[str]:
    return [x.strip().lower() for x in os.environ.get(name, "").split(",") if x.strip()]


@dataclass
class MailAccount:
    name: str          # "gmail" or "yahoo"
    host: str
    user: str
    password: str
    is_gmail: bool = False

    @property
    def configured(self) -> bool:
        return bool(self.user and self.password)


@dataclass
class Settings:
    data_dir: Path
    anthropic_api_key: str
    model: str
    dry_run: bool
    backfill_days: int
    min_confidence: float
    junk_folder: str
    partner_name: str
    owner_name: str
    allow_senders: list[str]
    messages_db: Path
    gmail: MailAccount
    yahoo: MailAccount
    mail_accounts: list[MailAccount] = field(default_factory=list)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "todo.db"


def load_settings(env_file: Path | None = None) -> Settings:
    load_env(env_file or PROJECT_ROOT / ".env")
    data_dir = Path(os.environ.get("TODO_DATA_DIR", PROJECT_ROOT / "data")).expanduser()
    data_dir.mkdir(parents=True, exist_ok=True)
    gmail = MailAccount(
        name="gmail",
        host=os.environ.get("GMAIL_IMAP_HOST", "imap.gmail.com"),
        user=os.environ.get("GMAIL_USER", ""),
        password=os.environ.get("GMAIL_APP_PASSWORD", "").replace(" ", ""),
        is_gmail=True,
    )
    yahoo = MailAccount(
        name="yahoo",
        host=os.environ.get("YAHOO_IMAP_HOST", "imap.mail.yahoo.com"),
        user=os.environ.get("YAHOO_USER", ""),
        password=os.environ.get("YAHOO_APP_PASSWORD", "").replace(" ", ""),
    )
    s = Settings(
        data_dir=data_dir,
        anthropic_api_key=os.environ.get("ANTHROPIC_API_KEY", ""),
        model=os.environ.get("TODO_MODEL", "claude-opus-5-5"),
        dry_run=_bool("TODO_DRY_RUN", True),
        backfill_days=int(os.environ.get("TODO_BACKFILL_DAYS", "14")),
        min_confidence=float(os.environ.get("TODO_MIN_CONFIDENCE", "0.7")),
        junk_folder=os.environ.get("JUNK_FOLDER", "Auto-Junk"),
        partner_name=os.environ.get("PARTNER_NAME", "Liv"),
        owner_name=os.environ.get("OWNER_NAME", "Rob"),
        allow_senders=_list("ALLOW_SENDERS"),
        messages_db=Path(os.environ.get("MESSAGES_DB", "~/Library/Messages/chat.db")).expanduser(),
        gmail=gmail,
        yahoo=yahoo,
    )
    s.mail_accounts = [a for a in (gmail, yahoo) if a.configured]
    return s
