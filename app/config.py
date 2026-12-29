from functools import lru_cache
from urllib.parse import urlparse

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "local"
    database_url: str = ""
    app_database_url: str = "sqlite:///./data/analyst_app.db"
    database_sslmode: str = "require"
    redis_url: str = "redis://localhost:6379/0"
    allowed_tables: str = ""
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-120b"
    max_result_rows: int = Field(default=500, ge=1, le=10_000)
    max_query_seconds: int = Field(default=15, ge=1, le=120)
    max_explain_cost: float = Field(default=300_000, gt=0)
    max_approved_explain_cost: float = Field(default=150_000_000, gt=0)
    rate_limit_per_minute: int = Field(default=120, ge=1, le=10_000)
    api_key: str = "local-demo-key-change-me"
    oidc_issuer: str = ""
    oidc_audience: str = ""
    oidc_jwks_url: str = ""
    oidc_client_id: str = ""
    oidc_redirect_uri: str = ""
    oidc_organization_id: str = ""
    oidc_organization_claim: str = "organization_id"
    oidc_roles_claim: str = "roles"

    @model_validator(mode="after")
    def validate_deployment_settings(self):
        if self.max_approved_explain_cost <= self.max_explain_cost:
            raise ValueError("MAX_APPROVED_EXPLAIN_COST must exceed MAX_EXPLAIN_COST")
        mode = self.app_env.lower()
        if mode not in {"local", "test", "staging", "production"}:
            raise ValueError("APP_ENV must be local, test, staging, or production")
        if mode in {"production", "staging"}:
            if not all((self.oidc_issuer, self.oidc_audience, self.oidc_jwks_url,
                        self.oidc_organization_id, self.oidc_client_id, self.oidc_redirect_uri)):
                raise ValueError(
                    "OIDC issuer, audience, JWKS URL, organization, client ID, and redirect URI "
                    "are required outside local mode"
                )
            if (
                urlparse(self.oidc_issuer).scheme != "https"
                or urlparse(self.oidc_jwks_url).scheme != "https"
                or urlparse(self.oidc_redirect_uri).scheme != "https"
            ):
                raise ValueError("OIDC issuer, JWKS URL, and redirect URI must use HTTPS outside local mode")
            if self.database_url and self.database_sslmode != "verify-full":
                raise ValueError(
                    "Production source database connections require DATABASE_SSLMODE=verify-full"
                )
            if urlparse(self.redis_url).scheme != "rediss":
                raise ValueError("REDIS_URL must use TLS outside local mode")
            if not self.app_database_url.startswith(("postgresql://", "postgresql+")):
                raise ValueError("APP_DATABASE_URL must use PostgreSQL outside local mode")
        return self

    @property
    def table_allowlist(self) -> set[tuple[str, str]]:
        parsed: set[tuple[str, str]] = set()
        for item in self.allowed_tables.split(","):
            parts = item.strip().split(".")
            if len(parts) == 2 and all(parts):
                parsed.add((parts[0].lower(), parts[1].lower()))
        return parsed


@lru_cache
def get_settings() -> Settings:
    return Settings()

