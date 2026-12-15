"""
Inisialisasi koneksi Firebase Admin SDK & Cloud Firestore (Data Access Layer).
"""
import firebase_admin
from firebase_admin import credentials, firestore, auth as fb_auth  # noqa: F401  (fb_auth di-re-export)

from app.core.config import settings

# Prioritaskan serviceAccountKey.json, atau file JSON service account yang ada di secrets/
_cert_path = settings.SECRETS_DIR / "serviceAccountKey.json"
if not _cert_path.exists():
    _json_files = sorted(settings.SECRETS_DIR.glob("*.json"))
    if _json_files:
        _cert_path = _json_files[0]

if not firebase_admin._apps:
    firebase_admin.initialize_app(credentials.Certificate(str(_cert_path)))

db = firestore.client()

# Nama koleksi / dokumen Firestore (satu sumber kebenaran — 100% Firebase)
COL_SETTINGS = "settings"
DOC_CALIBRATION = "calibration"
DOC_CALIBRATION_KONTROL = "calibration_kontrol"
COL_CONTROL = "control"
DOC_SERVO_COMMAND = "servo_command"
DOC_SERVO_ACK = "servo_ack"
DOC_DEVICE_STATUS = "device_status"
COL_INTERNAL_SECRETS = "internal_secrets"
DOC_ESP32_AUTH = "esp32_auth"
COL_FEEDING_LOGS = "feeding_logs"
COL_SAMPLING_FCR = "sampling_fcr"
COL_SENSOR_LATEST = "sensor_latest"
COL_SENSOR_HISTORY_DAILY = "sensor_history_daily"


def sync_esp32_auth_secret() -> None:
    """
    Menyinkronkan kunci perangkat ESP32 ke dokumen server-only `internal_secrets/esp32_auth`
    agar Firestore Security Rules dapat memverifikasi heartbeat/ACK dari ESP32 lintas jaringan.
    """
    try:
        db.collection(COL_INTERNAL_SECRETS).document(DOC_ESP32_AUTH).set(
            {
                "device_key": settings.DEVICE_API_KEY,
                "updated_at": firestore.SERVER_TIMESTAMP,
            },
            merge=True,
            timeout=8.0,
        )
    except Exception as e:
        print(f"[FIRESTORE SYNC ESP32 AUTH ERROR]: {e}")
