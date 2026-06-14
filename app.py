"""
app.py  — Single-command entry point
=====================================
Run with:   python app.py
Or:         USE_MOCK_DATA=true python app.py   (no Binance connection needed)

This file:
1. Configures loguru logging (file + console with colors)
2. Creates the data/ and logs/ directories if missing
3. Launches uvicorn with the FastAPI app

WHY NOT `uvicorn backend.api.app:app` DIRECTLY?
The assignment requires `python app.py` as the single run command.
This wrapper lets us set up directories, logging, and env vars
before handing off to uvicorn.
"""

import os
import sys

# ── Ensure data and logs directories exist ─────────────────
os.makedirs("data", exist_ok=True)
os.makedirs("logs", exist_ok=True)

# ── Configure loguru ───────────────────────────────────────
from loguru import logger

logger.remove()  # Remove default handler

# Console: colored, human-readable
logger.add(
    sys.stdout,
    format="<green>{time:HH:mm:ss}</green> | <level>{level: <8}</level> | <cyan>{name}</cyan>:<cyan>{line}</cyan> — <level>{message}</level>",
    level="INFO",
    colorize=True,
)

# File: JSON-structured for log aggregation (e.g., Datadog, ELK)
logger.add(
    "logs/quant_dashboard.log",
    format="{time:YYYY-MM-DD HH:mm:ss} | {level} | {name}:{line} — {message}",
    level="DEBUG",
    rotation="10 MB",     # Rotate when file reaches 10MB
    retention="7 days",   # Keep 7 days of logs
    compression="zip",    # Compress old logs
)

logger.info("=" * 60)
logger.info("  Quant Dashboard — Starting up")
logger.info("=" * 60)

# ── Add backend to Python path ────────────────────────────
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "backend"))

import uvicorn
from backend.config import settings

if __name__ == "__main__":
    logger.info(f"API server: http://{settings.API_HOST}:{settings.API_PORT}")
    logger.info(f"API docs:   http://localhost:{settings.API_PORT}/docs")
    logger.info(f"Database:   {settings.DB_DRIVER}")
    logger.info(f"Mock mode:  {os.environ.get('USE_MOCK_DATA', 'false')}")

    uvicorn.run(
        "backend.api.app:app",
        host=settings.API_HOST,
        port=settings.API_PORT,
        reload=settings.DEBUG,          # Hot-reload on code changes
        log_level="warning",            # Suppress uvicorn's own logs (loguru handles it)
        ws_ping_interval=20,            # WebSocket keepalive
        ws_ping_timeout=30,
    )
