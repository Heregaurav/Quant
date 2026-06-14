"""
backend/config.py
=================
WHAT: Central configuration management using pydantic-settings.
WHY:  pydantic-settings reads from environment variables AND .env files,
      validates types automatically (e.g., DB_PORT must be an int),
      and gives us a single source of truth for all config.

      The alternative (os.getenv everywhere) scatters config checks
      across files and has no type validation or defaults validation.

HOW:  Settings is a singleton loaded once at startup. All modules import
      `settings` from here. No magic strings anywhere else in the codebase.
"""

from pydantic_settings import BaseSettings
from pydantic import Field, field_validator
from typing import Literal


class Settings(BaseSettings):
    # =========================================================
    # APPLICATION
    # =========================================================
    APP_NAME: str = "Quant Dashboard"
    APP_VERSION: str = "1.0.0"
    DEBUG: bool = True

    @field_validator("DEBUG", mode="before")
    @classmethod
    def parse_debug_flag(cls, value: object) -> object:
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in {"release", "prod", "production", "false", "0", "off", "no"}:
                return False
            if normalized in {"debug", "dev", "development", "true", "1", "on", "yes"}:
                return True
        return value

    # =========================================================
    # DATABASE
    # ---------------------------------------------------------
    # WHY BOTH SQLite AND PostgreSQL?
    # We default to SQLite for zero-friction local development.
    # When DB_DRIVER="postgresql+asyncpg", the same SQLAlchemy
    # ORM code works against PostgreSQL without any changes.
    # This is the "Scaling does not require rewriting" principle
    # from the assignment brief.
    # =========================================================
    DB_DRIVER: Literal["sqlite+aiosqlite", "postgresql+asyncpg"] = "sqlite+aiosqlite"
    DB_HOST: str = "localhost"
    DB_PORT: int = 5432
    DB_NAME: str = "quant_dashboard"
    DB_USER: str = "postgres"
    DB_PASSWORD: str = "postgres"
    SQLITE_PATH: str = "./data/quant.db"

    @property
    def DATABASE_URL(self) -> str:
        if self.DB_DRIVER == "sqlite+aiosqlite":
            return f"sqlite+aiosqlite:///{self.SQLITE_PATH}"
        return (
            f"postgresql+asyncpg://{self.DB_USER}:{self.DB_PASSWORD}"
            f"@{self.DB_HOST}:{self.DB_PORT}/{self.DB_NAME}"
        )

    # =========================================================
    # BINANCE WEBSOCKET
    # ---------------------------------------------------------
    # WHY BINANCE TESTNET?
    # The assignment references a "provided HTML WebSocket tool".
    # We target the real Binance stream endpoint, but fall back
    # to the testnet so development works without real credentials.
    # The ingestion engine is decoupled from the data source —
    # swapping to a different exchange just changes this URL.
    # =========================================================
    BINANCE_WS_BASE: str = "wss://stream.binance.com:9443/stream"
    BINANCE_REST_BASE: str = "https://api.binance.com"

    # Default symbol pairs to monitor on startup
    DEFAULT_SYMBOLS: list[str] = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT"]

    # =========================================================
    # INGESTION ENGINE
    # ---------------------------------------------------------
    # WHY BATCH INSERTS?
    # Binance sends ~5-10 ticks/second per symbol. Writing each
    # tick individually would mean 10-40 DB round-trips/second.
    # Batching into groups of TICK_BATCH_SIZE reduces that to
    # ~1-2 writes/second with no data loss. The tradeoff is a
    # tiny write latency (TICK_FLUSH_INTERVAL seconds max).
    # =========================================================
    TICK_BATCH_SIZE: int = 50       # Number of ticks per DB batch insert
    TICK_FLUSH_INTERVAL: float = 1.0  # Max seconds between flushes

    # =========================================================
    # ANALYTICS ENGINE
    # ---------------------------------------------------------
    # WHY SEPARATE WINDOWS FOR DIFFERENT ANALYTICS?
    # Rolling correlation and z-score need different history depths.
    # Correlation needs 30+ points for statistical significance.
    # Z-score typically uses 20 bars (industry standard for pairs).
    # ADF test needs 50+ bars to be meaningful (Engle & Granger).
    # =========================================================
    DEFAULT_ROLLING_WINDOW: int = 30    # Default bars for rolling stats
    MIN_BARS_FOR_CORRELATION: int = 30  # Min bars before computing corr
    MIN_BARS_FOR_ZSCORE: int = 20       # Min bars before computing z-score
    MIN_BARS_FOR_ADF: int = 50          # Min bars before ADF is reliable
    ZSCORE_ALERT_THRESHOLD: float = 2.0 # Default alert trigger threshold

    # =========================================================
    # RESAMPLING TIMEFRAMES
    # =========================================================
    SUPPORTED_TIMEFRAMES: list[str] = ["1s", "1m", "5m"]

    # =========================================================
    # API SERVER
    # =========================================================
    API_HOST: str = "0.0.0.0"
    API_PORT: int = 8000
    CORS_ORIGINS: list[str] = ["http://localhost:3000", "http://localhost:3001", "*"]

    # =========================================================
    # LOGGING
    # =========================================================
    LOG_LEVEL: str = "INFO"
    LOG_FILE: str = "./logs/quant_dashboard.log"

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        case_sensitive = True


# Singleton instance — import this everywhere
settings = Settings()
