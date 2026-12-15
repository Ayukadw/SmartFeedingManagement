"""
Konfigurasi aplikasi 100% Cloud Firestore (Firebase) yang dibaca dari file .env.

Seluruh variabel environment dikumpulkan di satu tempat agar lapisan lain
cukup melakukan `from app.core.config import settings`.
"""
import os
from pathlib import Path

from dotenv import load_dotenv

# Root proyek (folder yang berisi .env dan secrets/)
PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env", override=True)


class Settings:
    APP_TITLE: str = "Smart Feeder API - 100% Cloud Firestore (Firebase)"
    DATA_SOURCE: str = "firestore"

    # Masa berlaku cache telemetry in-memory (menghemat kuota baca Firestore Spark Plan)
    SENSOR_LATEST_CACHE_TTL: float = float(os.getenv("SENSOR_LATEST_CACHE_TTL", "10.0"))
    SENSOR_HISTORY_CACHE_TTL: float = float(os.getenv("SENSOR_HISTORY_CACHE_TTL", "45.0"))

    # Admin & Device Security (wajib diisi melalui file .env)
    JWT_SECRET: str = os.getenv("JWT_SECRET", "change-me-in-env-jwt-secret")
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_HOURS: int = int(os.getenv("JWT_EXPIRE_HOURS", "24"))
    ADMIN_USERNAME: str = os.getenv("ADMIN_USERNAME", "admin")
    ADMIN_PASSWORD: str = os.getenv("ADMIN_PASSWORD", "change-me-in-env-admin-password")
    DEVICE_API_KEY: str = os.getenv("DEVICE_API_KEY", "change-me-in-env-device-key")

    # ESP32 dianggap online jika polling lokal atau heartbeat Cloud Firestore terakhir <= N detik
    ESP32_ONLINE_THRESHOLD_SEC: int = int(os.getenv("ESP32_ONLINE_THRESHOLD_SEC", "45"))

    # Firebase service account
    SECRETS_DIR: Path = PROJECT_ROOT / "secrets"


settings = Settings()
