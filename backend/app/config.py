from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    groq_api_key: str
    groq_model: str = "openai/gpt-oss-120b"
    google_api_key: str
    app_env: str = "development"
    cors_origins: str = "http://localhost:8100,http://localhost:4200"
    jwt_secret: str = "change-me-in-production"
    jwt_expire_minutes: int = 60 * 24 * 7  # 7 days
    registration_enabled: bool = True
    registration_allowed_emails: str = ""
    bcrypt_rounds: int = 12
    # Article chunking, in characters. Changing these needs a re-index:
    # python scripts/backfill_chunks.py --rebuild
    chunk_size: int = 1000
    chunk_overlap: int = 150

    @model_validator(mode="after")
    def check_production_secret(self) -> "Settings":
        if self.app_env == "production" and self.jwt_secret == "change-me-in-production":
            raise ValueError("JWT_SECRET must be set to a secure value in production")
        return self

    @model_validator(mode="after")
    def check_chunking(self) -> "Settings":
        # The upper bound keeps a chunk under the embedding model's input limit.
        if not 100 <= self.chunk_size <= 6000 or not 0 <= self.chunk_overlap <= self.chunk_size // 2:
            raise ValueError("CHUNK_SIZE must be 100-6000 and CHUNK_OVERLAP at most half of it")
        return self

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",")]

    @property
    def allowed_emails_list(self) -> tuple[str, ...]:
        return tuple(
            token.lower().strip()
            for token in self.registration_allowed_emails.split(",")
            if token.strip()
        )


settings = Settings()
