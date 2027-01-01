from pathlib import Path
from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    mongodb_uri: str = Field(
        default="mongodb://localhost:27017",
        validation_alias=AliasChoices("MONGODB_URI", "MONGO_URL", "MONGODB_URL"),
    )
    mongodb_db_name: str = Field(
        default="email_automation",
        validation_alias=AliasChoices("MONGODB_DB_NAME", "MONGO_DB_NAME"),
    )

    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_email: str = "vanshjeet77@gmail.com"
    smtp_app_password: str = ""
    sender_name: str = "Vanshjeet"

    gmail_client_id: str = ""
    gmail_client_secret: str = ""
    gmail_refresh_token: str = ""

    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"

    admin_username: str = "admin"
    admin_password: str = "changeme123"
    jwt_secret: str = "dev-insecure-secret-key-please-change-in-env-32bytes"
    jwt_expire_hours: int = 24

    send_delay_seconds: float = 2.5
    resume_dir: str = "data/resumes"

    def resolved_resume_dir(self) -> Path:
        p = Path(self.resume_dir)
        return p if p.is_absolute() else (BASE_DIR / p)


settings = Settings()
