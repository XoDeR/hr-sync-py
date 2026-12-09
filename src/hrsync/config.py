from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="HRSYNC_", env_file=".env", extra="ignore")

    database_dsn: SecretStr = SecretStr("postgresql://hrsync:hrsync@localhost:5432/hrsync")
    sf_base_url: str = "http://localhost:8001"
    sf_token: SecretStr = SecretStr("sf-dev-token")
    wfm_base_url: str = "http://localhost:8002"
    wfm_token: SecretStr = SecretStr("wfm-dev-token")
    api_tokens: SecretStr = SecretStr("admin-token:hr_admin,mgr-token-s1:store_manager:S001")
    http_timeout: float = 10.0


@lru_cache
def get_settings() -> Settings:
    return Settings()