from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://ontime:ontime@localhost:5432/ontime"
    jwt_secret: str
    token_secret: str
    public_base_url: str = "http://localhost:8080"

    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    public_email_from: str = ""

    shared_bot_token: str = ""
    shared_bot_username: str = ""
    telegram_webhook_secret: str = ""

    credentials_key: str

    google_client_id: str = ""
    google_client_secret: str = ""
    google_webhook_secret: str = ""

    llm_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai/"
    llm_api_key: str = ""
    llm_model: str = "gemini-3.8-flash"
    whisper_model: str = "small"

    run_scheduler: bool = False
    # local testing: Google is replaced by app.adapters.dev_google, so GOOGLE_* may stay empty
    development_mode: bool = False
    storage_path: str = "./storage/photos"


settings = Settings()
