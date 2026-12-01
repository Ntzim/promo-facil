"""Configuração da aplicação carregada de variáveis de ambiente.

Segredos são tipados como ``SecretStr`` para nunca aparecerem em ``repr``/logs.
"""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        # Compose repassa variáveis opcionais ausentes como "": trate como não definidas.
        env_ignore_empty=True,
    )

    app_name: str = "PromoFacil API"
    app_env: Literal["local", "test", "staging", "production"] = "local"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    # Conexão de runtime: papel SEM BYPASSRLS (promofacil_app).
    database_url: SecretStr
    redis_url: SecretStr

    health_check_timeout_seconds: float = Field(default=2.0, gt=0, le=10)

    # --- Autenticação ---
    jwt_secret: SecretStr
    access_token_ttl_seconds: int = Field(default=900, ge=60, le=3600)
    refresh_token_ttl_days: int = Field(default=30, ge=1, le=90)
    invitation_ttl_hours: int = Field(default=72, ge=1, le=720)
    # Cookie do refresh token com flag Secure. Só desligue em desenvolvimento HTTP local.
    cookie_secure: bool = True
    # Cadastro self-service de tenants. Desligado até a fase SaaS; use a CLI de bootstrap.
    registration_enabled: bool = False
    login_max_attempts: int = Field(default=5, ge=1, le=50)
    login_window_seconds: int = Field(default=900, ge=60, le=86400)

    # --- Criptografia de credenciais de terceiros ---
    # Formato: "1:<base64 32 bytes>,2:<base64 32 bytes>". Ausente => cripto indisponível.
    credentials_encryption_keys: SecretStr | None = None
    credentials_encryption_active_version: int | None = None

    # --- URLs públicas ---
    # Endereço do frontend (redirecionamento após OAuth de marketplace).
    app_public_url: str = "http://127.0.0.1:3010"

    # --- Mercado Livre (app da PLATAFORMA; cada tenant autoriza a própria conta via OAuth) ---
    mercadolivre_client_id: str | None = None
    mercadolivre_client_secret: SecretStr | None = None
    # Deve ser idêntico ao cadastrado no DevCenter, ex.:
    # https://seu-dominio/api/v1/integrations/mercadolivre/callback
    mercadolivre_redirect_uri: str | None = None

    # --- Inteligência de preços ---
    # Preço mais velho que isto não pode ser divulgado sem nova verificação.
    price_max_age_minutes: int = Field(default=60, ge=5, le=1440)
    # Variação acima deste % em relação à última leitura exige confirmação.
    price_change_review_pct: int = Field(default=50, ge=10, le=95)

    # --- WhatsApp por QR (serviço interno, NÃO oficial). Ver docs/CHANNELS.md ---
    whatsapp_service_url: str | None = None
    whatsapp_service_token: SecretStr | None = None

    # --- Integrações HTTP ---
    integration_http_timeout_seconds: float = Field(default=15.0, gt=0, le=60)

    @field_validator("database_url")
    @classmethod
    def _validate_database_url(cls, v: SecretStr) -> SecretStr:
        if not v.get_secret_value().startswith("postgresql+psycopg://"):
            raise ValueError("DATABASE_URL deve usar o driver 'postgresql+psycopg://'")
        return v

    @field_validator("redis_url")
    @classmethod
    def _validate_redis_url(cls, v: SecretStr) -> SecretStr:
        if not v.get_secret_value().startswith(("redis://", "rediss://")):
            raise ValueError("REDIS_URL deve começar com 'redis://' ou 'rediss://'")
        return v

    @field_validator("jwt_secret")
    @classmethod
    def _validate_jwt_secret(cls, v: SecretStr) -> SecretStr:
        if len(v.get_secret_value()) < 32:
            raise ValueError("JWT_SECRET precisa ter ao menos 32 caracteres")
        return v

    @model_validator(mode="after")
    def _production_guards(self) -> "Settings":
        if self.app_env == "production" and not self.cookie_secure:
            raise ValueError("COOKIE_SECURE deve ser true em produção")
        keys, version = self.credentials_encryption_keys, self.credentials_encryption_active_version
        if (keys is None) != (version is None):
            raise ValueError(
                "Defina CREDENTIALS_ENCRYPTION_KEYS e CREDENTIALS_ENCRYPTION_ACTIVE_VERSION juntos"
            )
        return self

    @property
    def mercadolivre_configured(self) -> bool:
        return bool(
            self.mercadolivre_client_id
            and self.mercadolivre_client_secret
            and self.mercadolivre_redirect_uri
        )

    @property
    def docs_enabled(self) -> bool:
        """OpenAPI/Swagger só fora de produção."""
        return self.app_env != "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
