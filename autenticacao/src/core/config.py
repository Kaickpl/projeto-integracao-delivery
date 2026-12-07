from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


class Settings(BaseSettings):
    DATABASE_URL: SecretStr
    JWT_PRIVATE_KEY_PATH: Path = Path("./keys/jwt-private.pem")
    JWT_OLD_PUBLIC_KEYS_DIR: Path = Path("./keys/anteriores")
    JWT_KEY_ID: str = "identidade-dev-1"
    JWT_ISSUER: str = "http://localhost:8001"
    JWT_ACCESS_TOKEN_MINUTES: int = 25
    PERFIS_URL: str = "http://perfis:8002"
    PERFIS_STATUS_SERVICE_TOKEN: SecretStr = SecretStr("")
    PERFIS_SERVICE_TOKEN: SecretStr = SecretStr("")
    AUTORIZACAO_URL: str = "http://autorizacao:8003"
    AUTORIZACAO_SERVICE_TOKEN: SecretStr = SecretStr("")
    INTEGRATION_TIMEOUT_SECONDS: float = 2.0
    OAUTH_CLIENT_ID: str = "delivery-app"
    OAUTH_REDIRECT_URI: str = "http://localhost:3000/oauth/callback"
    OAUTH_REDIRECT_URIS: str = ""
    CORS_ORIGENS_PERMITIDAS: str = "http://localhost:3000,http://localhost:5173"
    JWT_AUDIENCE: str = "delivery-api"
    OAUTH_CLIENT_CREDENTIALS_ENABLED: bool = False
    OAUTH_SERVICE_TOKEN_MINUTES: int = 10
    SENHA_RECUPERACAO_MINUTOS: int = 10
    SENHA_RECUPERACAO_URL: str = "http://localhost:3000/redefinir-senha"
    EMAIL_PROVIDER: Literal["smtp", "resend", "brevo"] = "smtp"
    RESEND_API_KEY: SecretStr = SecretStr("")
    BREVO_API_KEY: SecretStr = SecretStr("")
    EMAIL_REMETENTE: str = ""
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_SEGURANCA: Literal["starttls", "ssl", "nenhuma"] = "starttls"
    SMTP_USUARIO: str = ""
    SMTP_SENHA: SecretStr = SecretStr("")
    SMTP_REMETENTE: str = "Zeppel <nao-responda@zeppel.local>"

    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[2] / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    @field_validator("DATABASE_URL")
    @classmethod
    def validar_driver(cls, valor: SecretStr) -> SecretStr:
        try:
            url = make_url(valor.get_secret_value())
        except (ArgumentError, ValueError):
            raise ValueError("DATABASE_URL inválida") from None
        if url.drivername != "postgresql+psycopg":
            raise ValueError("DATABASE_URL deve usar postgresql+psycopg://")
        return valor

    @field_validator("JWT_ACCESS_TOKEN_MINUTES")
    @classmethod
    def validar_duracao_token(cls, valor: int) -> int:
        if valor != 25:
            raise ValueError("JWT_ACCESS_TOKEN_MINUTES deve ser 25 conforme os requisitos")
        return valor

    @field_validator("OAUTH_SERVICE_TOKEN_MINUTES")
    @classmethod
    def validar_duracao_token_servico(cls, valor: int) -> int:
        if not 1 <= valor <= 15:
            raise ValueError("OAUTH_SERVICE_TOKEN_MINUTES deve estar entre 1 e 15")
        return valor

    @field_validator("SENHA_RECUPERACAO_URL")
    @classmethod
    def validar_url_recuperacao(cls, valor: str) -> str:
        url = urlsplit(valor)
        local = url.hostname in {"localhost", "127.0.0.1", "::1"}
        if (
            not url.hostname
            or (url.scheme != "https" and not (local and url.scheme == "http"))
            or url.username is not None
            or "?" in valor
            or "#" in valor
        ):
            raise ValueError("SENHA_RECUPERACAO_URL deve apontar para uma página HTTPS ou local")
        return valor

    @field_validator("SENHA_RECUPERACAO_MINUTOS")
    @classmethod
    def validar_validade_recuperacao(cls, valor: int) -> int:
        if not 1 <= valor <= 120:
            raise ValueError("SENHA_RECUPERACAO_MINUTOS deve estar entre 1 e 120")
        return valor

    @property
    def oauth_redirect_uris_permitidos(self) -> set[str]:
        return {self.OAUTH_REDIRECT_URI, *(uri.strip() for uri in self.OAUTH_REDIRECT_URIS.split(",") if uri.strip())}
