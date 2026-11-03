"""Application configuration for ObsidianSurveilance."""

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    app_name: str = "ObsidianSurveilance"
    debug: bool = False
    demo_mode: bool = True
    detection_confidence: float = 0.5
    max_cameras: int = 16
    host: str = "0.0.0.0"  # noqa: S104 — intentional: service binds to all interfaces for site camera access
    port: int = 8000

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"


settings = Settings()
