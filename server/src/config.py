"""Load and validate application settings before serving requests."""

from pathlib import Path
from typing import Annotated, ClassVar, Self
from urllib.parse import urlparse

from pydantic import (
    BaseModel,
    Field,
    FiniteFloat,
    SecretStr,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"
MSAL_RESERVED_SCOPES = frozenset({"openid", "profile", "offline_access"})


class _EmployeeGroupConfig(BaseModel):
    id: str = ""
    profile_batch_size: int = Field(default=10, ge=1, le=20)
    profile_retries: int = Field(default=3, ge=0)
    profile_batch_interval_seconds: FiniteFloat = Field(default=1.0, ge=0)


class _GraphConfig(BaseModel):
    client_id: str = ""
    tenant_id: str = ""
    scopes: Annotated[tuple[str, ...], NoDecode] = ()
    employee_group: _EmployeeGroupConfig = Field(default_factory=_EmployeeGroupConfig)
    redirect_uri: str = Field(default="", min_length=1, validate_default=True)

    @field_validator("scopes", mode="before")
    @classmethod
    def parse_graph_scopes(cls, value: str | tuple[str, ...]) -> tuple[str, ...]:
        scopes = value.split() if isinstance(value, str) else value
        result = tuple(
            scope for scope in scopes if scope.lower() not in MSAL_RESERVED_SCOPES
        )
        return result

    @field_validator("redirect_uri")
    @classmethod
    def validate_redirect_uri(cls, value: str) -> str:
        redirect = urlparse(value)
        if redirect.scheme not in {"http", "https"} or not redirect.netloc:
            raise ValueError("GRAPH__REDIRECT_URI must be an HTTP URL")
        return value


class _PostgresConfig(BaseModel):
    db: str = ""
    user: str = ""
    password: str = ""
    host: str = "127.0.0.1"
    port: int = 5432


class _StudioAuthConfig(BaseModel):
    service_key: SecretStr | None = None
    encryption_key: SecretStr | None = None
    redirect_uri: str | None = None

    @model_validator(mode="after")
    def validate_auth_keys(self) -> Self:
        if self.service_key is None and self.encryption_key is None:
            return self
        if self.service_key is None or self.encryption_key is None:
            raise ValueError("Studio authentication requires both keys")
        service_key = self.service_key.get_secret_value()
        if (
            len(service_key) < 32
            or service_key == self.encryption_key.get_secret_value()
        ):
            raise ValueError(
                "Studio authentication requires a separate service key of at least 32 characters"
            )
        return self


class _DeleteEndpointConfig(BaseModel):
    employee: bool = False
    ubwfris: bool = False


class _IngestionConfig(BaseModel):
    max_tokens: int = Field(default=512, gt=0)


class _OpenAIConfig(BaseModel):
    host: str = "https://api.tokenfactory.nebius.com/v1/"
    api_key: str = ""
    embedding_model: str = Field(default="Qwen/Qwen3-Embedding-8B", min_length=1)
    embedding_dimension: int = Field(default=4096, gt=0)


class _TypeDbConfig(BaseModel):
    host: str = "127.0.0.1"
    port_rpc: int = Field(default=1729, gt=0)
    port_http: int = Field(default=8000, gt=0)
    tls_enabled: bool = False
    username: str = ""
    password: str = ""
    database: str = "han"


class _QdrantConfig(BaseModel):
    host: str = "127.0.0.1"
    port_rpc: int = Field(default=6334, gt=0)
    port_http: int = Field(default=6333, gt=0)
    api_key: str | None = None
    collection: str = "han"
    https: bool = False

    @field_validator("api_key")
    @classmethod
    def validate_api_key(cls, value: str | None) -> str | None:
        if value == "":
            value = None
        return value


class Config(BaseSettings):
    model_config: ClassVar[SettingsConfigDict] = SettingsConfigDict(
        env_file=ENV_FILE,
        env_nested_delimiter="__",
        extra="ignore",
    )

    stream_progress_interval_seconds: float = Field(default=0.25, ge=0)
    postgres: _PostgresConfig = Field(default_factory=_PostgresConfig)
    graph: _GraphConfig = Field(default_factory=_GraphConfig)
    studio_auth: _StudioAuthConfig = Field(default_factory=_StudioAuthConfig)
    delete_endpoints: _DeleteEndpointConfig = Field(
        default_factory=_DeleteEndpointConfig
    )
    ingestion: _IngestionConfig = Field(default_factory=_IngestionConfig)
    openai: _OpenAIConfig = Field(default_factory=_OpenAIConfig)
    typedb: _TypeDbConfig = Field(default_factory=_TypeDbConfig)
    qdrant: _QdrantConfig = Field(default_factory=_QdrantConfig)


config = Config()
