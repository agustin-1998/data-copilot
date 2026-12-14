"""Settings read from environment variables and from the repository's .env file."""

from functools import lru_cache
from pathlib import Path

from pydantic import PositiveFloat, PositiveInt, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

# backend/src/data_copilot/config.py -> repository root
REPO_ROOT = Path(__file__).resolve().parents[3]

OWNER_ROLE = "copilot_owner"
READER_ROLE = "copilot_reader"


class Settings(BaseSettings):
    """Environment variables win over values in .env."""

    model_config = SettingsConfigDict(env_file=REPO_ROOT / ".env", extra="ignore")

    database_host: str = "localhost"
    database_port: int = 5432
    database_name: str = "copilot"
    # Only migrations and the seed use the owner role, so its password is optional:
    # in production only the one-shot migrate service gets it, never the running API (issue #31).
    copilot_owner_password: SecretStr | None = None
    copilot_reader_password: SecretStr

    # Web app model (ADRs 0008 and 0009). The keys are optional here, so the
    # database tools and the tests run without them; build_llm() requires them.
    groq_api_key: SecretStr | None = None
    groq_model: str = "openai/gpt-oss-120b"
    groq_base_url: str = "https://api.groq.com/openai/v1"
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-3.1-flash-lite"
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai/"

    # The web app's origin: the only one CORS lets call the API (issue #26).
    web_app_origin: str = "http://localhost:3000"

    # Guards for the public API (issue #30, ADR 0012). Positive only: a zero
    # would refuse every question or answer every one with 504.
    questions_per_visitor_per_day: PositiveInt = 10
    questions_per_day: PositiveInt = 150
    question_deadline_seconds: PositiveFloat = 90
    pause_max_age_seconds: PositiveFloat = 15 * 60
    # Addresses allowed to set X-Forwarded-For, comma-separated: Caddy's in production.
    # Requests from anywhere else count against their own socket address.
    trusted_proxies: str = "127.0.0.1"

    @field_validator("trusted_proxies")
    @classmethod
    def _no_wildcard_proxy(cls, value: str) -> str:
        # "*" trusts X-Forwarded-For from anyone: every caller could pick a new IP and skip the limits.
        if "*" in (host.strip() for host in value.split(",")):
            raise ValueError("TRUSTED_PROXIES cannot be '*': name Caddy's address or network")
        return value

    def owner_url(self) -> URL:
        """Connection for migrations and the seed. The agent never uses it."""
        return self._url(OWNER_ROLE, self._owner_password())

    def reader_url(self) -> URL:
        """Read-only connection: the only one the agent uses."""
        return self._url(READER_ROLE, self.copilot_reader_password)

    def connect_kwargs(self, role: str) -> dict[str, str | int]:
        """Arguments for `psycopg.connect` as `role` (owner or reader)."""
        if role not in (OWNER_ROLE, READER_ROLE):
            raise ValueError(f"unknown role: {role}")
        password = self._owner_password() if role == OWNER_ROLE else self.copilot_reader_password
        return {
            "host": self.database_host,
            "port": self.database_port,
            "dbname": self.database_name,
            "user": role,
            "password": password.get_secret_value(),
        }

    def _owner_password(self) -> SecretStr:
        if self.copilot_owner_password is None:
            raise RuntimeError(
                "COPILOT_OWNER_PASSWORD is not set: migrations and the seed need it. "
                "In production, run them with the migrate service (docs/deploy.md)."
            )
        return self.copilot_owner_password

    def _url(self, role: str, password: SecretStr) -> URL:
        return URL.create(
            "postgresql+psycopg",
            username=role,
            password=password.get_secret_value(),
            host=self.database_host,
            port=self.database_port,
            database=self.database_name,
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
