"""
Pelacakan status kehadiran (online/offline) perangkat ESP32 secara Hybrid:
1. Prioritas 1 (Lokal): polling HTTP langsung dari ESP32 ke FastAPI (in-memory).
2. Prioritas 2 (Cloud): heartbeat `control/device_status` di Cloud Firestore
   agar dashboard tetap mendeteksi ESP32 Online meskipun laptop dan ESP32 berbeda WiFi/subnet.
"""
import socket
import time
from datetime import datetime, timezone
from typing import Optional

from app.core.config import settings
from app.core.firebase import db, COL_CONTROL, DOC_DEVICE_STATUS

_last_esp32_poll_time: Optional[datetime] = None
_last_local_source: str = "local_api"

# Cache pembacaan Firestore agar polling dashboard tiap 5 detik tetap hemat read
_CLOUD_PRESENCE_CACHE_TTL = 3.0
_cloud_presence_cache: dict = {"fetched_at": 0.0, "last_seen": None, "meta": {}}


def _coerce_utc_datetime(val) -> Optional[datetime]:
    """Mengonversi Firestore Timestamp / datetime / string ISO menjadi datetime UTC."""
    if val is None:
        return None
    if hasattr(val, "to_datetime"):
        dt = val.to_datetime()
    elif isinstance(val, datetime):
        dt = val
    elif isinstance(val, str):
        try:
            dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
        except Exception:
            return None
    else:
        return None

    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _read_cloud_presence(force_refresh: bool = False) -> tuple[Optional[datetime], dict]:
    """Membaca dokumen heartbeat `control/device_status` dari Cloud Firestore dengan cache singkat."""
    now_mono = time.monotonic()
    if not force_refresh and (now_mono - _cloud_presence_cache["fetched_at"] < _CLOUD_PRESENCE_CACHE_TTL):
        return _cloud_presence_cache["last_seen"], _cloud_presence_cache["meta"]

    try:
        doc = db.collection(COL_CONTROL).document(DOC_DEVICE_STATUS).get(timeout=5.0)
        if doc.exists:
            data = doc.to_dict() or {}
            last_seen = _coerce_utc_datetime(data.get("last_seen"))
            meta = {
                "ip": data.get("ip"),
                "rssi": data.get("rssi"),
                "mqtt_connected": data.get("mqtt_connected"),
                "source": data.get("source"),
                "uptime_sec": data.get("uptime_sec"),
            }
            _cloud_presence_cache["fetched_at"] = now_mono
            _cloud_presence_cache["last_seen"] = last_seen
            _cloud_presence_cache["meta"] = meta
            return last_seen, meta
        _cloud_presence_cache["fetched_at"] = now_mono
        _cloud_presence_cache["last_seen"] = None
        _cloud_presence_cache["meta"] = {}
    except Exception as e:
        print(f"[FIRESTORE DEVICE PRESENCE ERROR]: {e}")

    return _cloud_presence_cache["last_seen"], _cloud_presence_cache["meta"]


def mark_device_seen(source: str = "local_api") -> None:
    """Mencatat waktu terakhir ESP32 menghubungi backend FastAPI secara langsung."""
    global _last_esp32_poll_time, _last_local_source
    _last_esp32_poll_time = datetime.now(timezone.utc)
    _last_local_source = source


def get_presence() -> dict:
    """Mengembalikan status online ESP32 berdasarkan sinyal terbaru (FastAPI lokal atau Cloud Firestore)."""
    now = datetime.now(timezone.utc)
    cloud_last_seen, cloud_meta = _read_cloud_presence()

    best_time: Optional[datetime] = None
    best_mode = "offline"

    if _last_esp32_poll_time is not None:
        best_time = _last_esp32_poll_time
        best_mode = "local"

    if cloud_last_seen is not None and (best_time is None or cloud_last_seen > best_time):
        best_time = cloud_last_seen
        best_mode = "cloud"

    is_online = False
    diff_sec: Optional[float] = None
    if best_time is not None:
        diff_sec = max(0.0, (now - best_time).total_seconds())
        is_online = diff_sec <= settings.ESP32_ONLINE_THRESHOLD_SEC

    return {
        "is_esp32_online": is_online,
        "seconds_since_last_poll": round(diff_sec, 1) if diff_sec is not None else None,
        "connection_mode": best_mode if is_online else "offline",
        "esp32_ip": cloud_meta.get("ip"),
        "esp32_rssi": cloud_meta.get("rssi"),
        "mqtt_connected": cloud_meta.get("mqtt_connected"),
    }


def get_local_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"
