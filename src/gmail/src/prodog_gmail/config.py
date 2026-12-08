from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.fernet import Fernet
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from .dynamic_models import local_url

GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", hide_input_in_errors=True
    )

    app_mode: str = "demo"
    app_base_url: str = "http://127.0.0.1:8765"
    # Where OAuth callbacks return. Empty keeps this module's own page (/).
    dashboard_url: str = ""
    public_https_enabled: bool = False
    # Exact HTTPS tunnel origin accepted in addition to the browser-facing origin.
    tunnel_base_url: str = ""
    # Deployment configuration only; roles never come from the browser.
    admin_emails: str = ""
    google_client_id: str = ""
    google_client_secret: SecretStr = SecretStr("")
    token_encryption_key: SecretStr
    database_path: Path = Path("data/prodog.db")
    # Trained model from src/detector (not in Git). Empty = no detection, mails stay "not scanned".
    detector_model_path: Path | None = None
    dynamic_service_url: str = "http://127.0.0.1:8000"
    dynamic_default_model: str = ""
    dynamic_default_max_tokens: int = Field(default=2048, ge=1, le=32768)
    dynamic_default_base_url: str = "http://host.docker.internal:11434"
    # Server-side writes only. service_role bypasses RLS, so this key never reaches the browser.
    supabase_url: str = ""
    supabase_service_key: SecretStr = SecretStr("")
    # Synthetic demo only. Google mode derives user_id from Supabase Auth instead.
    supabase_user_id: str = ""
    session_ttl_seconds: int = Field(default=28800, ge=300, le=86400)

    @model_validator(mode="after")
    def validate_config(self):
        self.dynamic_service_url = local_url(self.dynamic_service_url)
        self.dynamic_default_base_url = local_url(self.dynamic_default_base_url, docker_host=True)
        if self.app_mode not in {"demo", "google"}:
            raise ValueError("APP_MODE must be demo or google")
        for name in ("app_base_url", "dashboard_url", "tunnel_base_url"):
            value = getattr(self, name)
            if name != "app_base_url" and not value:
                continue
            url = urlsplit(value)
            if (
                not url.hostname
                or "*" in url.netloc
                or not (
                    (self.public_https_enabled and url.scheme == "https")
                    or (name != "tunnel_base_url" and url.scheme == "http"
                        and url.hostname in {"127.0.0.1", "localhost"})
                )
                or url.username
                or url.password
                or url.path not in {"", "/"}
                or url.query
                or url.fragment
            ):
                raise ValueError(
                    f"{name.upper()} requires an HTTPS origin or local loopback HTTP origin"
                )
            setattr(self, name, value.rstrip("/"))
        try:
            Fernet(self.token_encryption_key.get_secret_value().encode("ascii"))
        except (ValueError, UnicodeError) as exc:
            raise ValueError("Set TOKEN_ENCRYPTION_KEY using scripts/setup_local.py") from exc
        return self

    @property
    def admin_email_set(self) -> set[str]:
        return {email.strip().casefold() for email in self.admin_emails.split(",") if email.strip()}

    @property
    def supabase_configured(self) -> bool:
        return bool(
            self.supabase_url
            and self.supabase_service_key.get_secret_value()
            and (self.app_mode == "google" or self.supabase_user_id)
        )

    @property
    def google_configured(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret.get_secret_value())

    @property
    def redirect_uri(self) -> str:
        return self.app_base_url + "/oauth/google/callback"


@lru_cache
def get_settings() -> Settings:
    return Settings()
