"""Settings, read from environment variables.

Secrets (database password, mail settings) are never written in code. They come from real environment variables or from
a KEY=VALUE file named by MTMS_ENV_FILE. Keep that file outside any synced or shared folder and readable by the service
account only. A real environment variable always wins over the file.
"""
import os
from pathlib import Path

ENV_FILES = [p for p in (os.getenv("MTMS_ENV_FILE"), str(Path(__file__).resolve().parents[2] / ".env")) if p]


def _load_env_file() -> None:
    """Read the KEY=VALUE files above, first one wins, without overriding real environment variables."""
    for name in ENV_FILES:
        env_file = Path(name)
        if not env_file.exists():
            continue
        for line in env_file.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env_file()


class Settings:
    database_url = os.getenv("MTMS_DATABASE_URL", "postgresql+psycopg://postgres@localhost:5432/mtms")
    database_configured = "MTMS_DATABASE_URL" in os.environ
    # Name shown in emails and page titles, and the currency word used in summaries.
    app_name = os.getenv("MTMS_APP_NAME", "Microtunnel management system")
    currency = os.getenv("MTMS_CURRENCY", "")
    decimals = int(os.getenv("MTMS_CURRENCY_DECIMALS", "2"))
    # Address people use to reach the system, e.g. https://system.example.com. Needed for password-reset emails.
    public_url = (os.getenv("MTMS_PUBLIC_URL") or "").rstrip("/")


settings = Settings()
