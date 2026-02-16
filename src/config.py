from pathlib import Path

from pydantic import Field, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

OPENAI_EMBEDDING_MODEL_DIMS: dict[str, int] = {
    "text-embedding-3-small": 1536,
    "text-embedding-3-large": 3072,
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    memory_db_path: Path = Field(default=Path("./data/memory.db"), alias="MEMORY_DB_PATH")
    openai_api_key: str = Field(alias="OPENAI_API_KEY")
    openai_base_url: str | None = Field(default=None, alias="OPENAI_BASE_URL")
    memory_embedding_model: str = Field(
        default="text-embedding-3-small",
        alias="MEMORY_EMBEDDING_MODEL",
    )
    memory_max_search_k: int = Field(default=50, gt=0, alias="MEMORY_MAX_SEARCH_K")

    @field_validator("openai_api_key")
    @classmethod
    def validate_openai_api_key(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("must be set and non-empty")
        return value.strip()

    @field_validator("memory_embedding_model")
    @classmethod
    def validate_embedding_model(cls, value: str) -> str:
        model_name = value.strip()
        if model_name not in OPENAI_EMBEDDING_MODEL_DIMS:
            supported = ", ".join(sorted(OPENAI_EMBEDDING_MODEL_DIMS))
            raise ValueError(f"unsupported model '{model_name}'. Supported: {supported}")
        return model_name

    @property
    def memory_embedding_dim(self) -> int:
        return OPENAI_EMBEDDING_MODEL_DIMS[self.memory_embedding_model]


ENV_HINTS = {
    "openai_api_key": "OPENAI_API_KEY",
    "openai_base_url": "OPENAI_BASE_URL",
    "memory_db_path": "MEMORY_DB_PATH",
    "memory_embedding_model": "MEMORY_EMBEDDING_MODEL",
    "memory_max_search_k": "MEMORY_MAX_SEARCH_K",
}


def load_settings() -> Settings:
    try:
        return Settings()
    except ValidationError as exc:
        lines = ["Invalid startup configuration:"]
        for err in exc.errors():
            loc = err.get("loc", ["unknown"])
            field = str(loc[0])
            env_name = ENV_HINTS.get(field, field)
            msg = err.get("msg", "invalid value")
            lines.append(f"- {env_name}: {msg}")
        lines.append("Fix environment values and restart the server.")
        raise RuntimeError("\n".join(lines)) from exc
