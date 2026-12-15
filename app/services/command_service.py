"""
Logika antrean perintah servo (Cloud Firestore: control/servo_command & control/servo_ack + cache memori).

Alur:
  1. Admin membuat perintah  -> status "pending" di control/servo_command
  2. ESP32 mengambil perintah pending (via FastAPI lokal atau Cloud Firestore fallback)
  3. ESP32 mengirim ACK (via FastAPI lokal atau Cloud Firestore control/servo_ack)
     -> backend menyelaraskan control/servo_command menjadi status "completed" & action "none"
"""
import time
import uuid
from datetime import datetime, timezone

from app.core.firebase import db, COL_CONTROL, DOC_SERVO_COMMAND, DOC_SERVO_ACK
from app.schemas.command import ServoCommand, ServoCommandAckInput

_IDLE_COMMAND = {"action": "none", "duration": 0, "status": "idle"}
_current_command: dict = dict(_IDLE_COMMAND)
_COMMAND_CACHE_TTL = 2.0
_last_command_sync_mono: float = 0.0


def _servo_ref():
    return db.collection(COL_CONTROL).document(DOC_SERVO_COMMAND)


def _servo_ack_ref():
    return db.collection(COL_CONTROL).document(DOC_SERVO_ACK)


def _format_iso(val) -> str:
    if val is None:
        return ""
    if hasattr(val, "to_datetime"):
        return val.to_datetime().astimezone(timezone.utc).isoformat()
    if isinstance(val, datetime):
        dt = val if val.tzinfo else val.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat()
    return str(val)


def _reconcile_cloud_ack(cmd_doc: dict) -> dict:
    """
    Jika perintah masih berstatus `pending`, cek apakah ESP32 sudah menulis konfirmasi
    eksekusi di `control/servo_ack` (jalur Cloud Firestore). Jika cocok, selaraskan
    `control/servo_command` agar dashboard dan antrean langsung bersih.
    """
    if not cmd_doc or cmd_doc.get("status") != "pending":
        return cmd_doc

    cmd_id = cmd_doc.get("command_id")
    if not cmd_id:
        return cmd_doc

    try:
        ack_snap = _servo_ack_ref().get(timeout=5.0)
        if not ack_snap.exists:
            return cmd_doc
        ack_data = ack_snap.to_dict() or {}
        if ack_data.get("command_id") == cmd_id and ack_data.get("status") in ("completed", "failed"):
            ack_status = ack_data.get("status", "completed")
            completed_at = ack_data.get("completed_at") or datetime.now(timezone.utc)
            ack_msg = ack_data.get("message") or "Perintah berhasil dieksekusi oleh ESP32 (Cloud Firestore)"
            _servo_ref().update({
                "status": ack_status,
                "action": "none",
                "completed_at": completed_at,
                "message": ack_msg,
            })
            updated = dict(cmd_doc)
            updated["status"] = ack_status
            updated["action"] = "none"
            updated["completed_at"] = completed_at
            updated["message"] = ack_msg
            return updated
    except Exception as e:
        print(f"[FIRESTORE RECONCILE ACK ERROR]: {e}")

    return cmd_doc


def _sync_command_from_firestore(force_refresh: bool = False) -> dict:
    """Menyelaraskan `_current_command` dengan Cloud Firestore (cache singkat 2 detik)."""
    global _current_command, _last_command_sync_mono
    now_mono = time.monotonic()
    if not force_refresh and (now_mono - _last_command_sync_mono < _COMMAND_CACHE_TTL):
        return _current_command

    try:
        snap = _servo_ref().get(timeout=5.0)
        if snap.exists:
            d = _reconcile_cloud_ack(snap.to_dict() or {})
            status = d.get("status", "idle")
            action = d.get("action", "none")
            if status == "pending" and action not in ("none", None, ""):
                _current_command = {
                    "command_id": d.get("command_id"),
                    "action": action,
                    "duration": int(d.get("duration", 0)),
                    "status": "pending",
                    "created_at": _format_iso(d.get("created_at")),
                }
            else:
                _current_command = {
                    "command_id": d.get("command_id"),
                    "action": "none",
                    "duration": 0,
                    "status": status,
                }
        else:
            _current_command = dict(_IDLE_COMMAND)
        _last_command_sync_mono = now_mono
    except Exception as e:
        print(f"[FIRESTORE GET COMMAND ERROR]: {e}")

    return _current_command


def get_current_command(force_refresh: bool = False) -> dict:
    return _sync_command_from_firestore(force_refresh=force_refresh)


def create_command(cmd: ServoCommand, requested_by: str) -> dict:
    """Membuat perintah servo unik dan menyimpannya ke Firestore & memori antrean"""
    global _current_command, _last_command_sync_mono
    command_id = str(uuid.uuid4())
    duration = max(1, min(60, cmd.duration)) if cmd.action in ["feed", "open"] else 0
    now = datetime.now(timezone.utc)

    try:
        _servo_ref().set({
            "command_id": command_id,
            "action": cmd.action,
            "duration": duration,
            "status": "pending",
            "requested_by": requested_by,
            "created_at": now
        })
    except Exception as e:
        print(f"[FIRESTORE SET COMMAND ERROR]: {e}")

    _current_command = {
        "command_id": command_id,
        "action": cmd.action,
        "duration": duration,
        "status": "pending",
        "created_at": now.isoformat()
    }
    _last_command_sync_mono = time.monotonic()
    return {
        "status": "success",
        "command_id": command_id,
        "message": f"Perintah {cmd.action} (durasi {duration}s) dikirim ke antrean ESP32",
        "data": {
            "command_id": command_id,
            "action": cmd.action,
            "duration": duration,
            "status": "pending"
        }
    }


def clear_command() -> None:
    """Mengosongkan antrean perintah servo"""
    global _current_command, _last_command_sync_mono
    _current_command = dict(_IDLE_COMMAND)
    _last_command_sync_mono = time.monotonic()
    try:
        _servo_ref().set({
            "status": "idle",
            "action": "none",
            "duration": 0,
            "completed_at": datetime.now(timezone.utc)
        }, merge=True)
    except Exception:
        pass


def get_pending_command_for_device() -> dict:
    """Mengambil perintah servo berstatus pending untuk ESP32 (sinkron lokal + cloud ACK)"""
    cur = _sync_command_from_firestore(force_refresh=True)
    if cur.get("status") == "pending" and cur.get("action") not in ["none", None, ""]:
        return {
            "status": "success",
            "has_command": True,
            "command_id": cur.get("command_id"),
            "action": cur.get("action"),
            "duration": int(cur.get("duration", 0)),
            "created_at": str(cur.get("created_at", ""))
        }

    return {
        "status": "success",
        "has_command": False,
        "action": "none",
        "duration": 0
    }


def acknowledge_command(ack: ServoCommandAckInput) -> dict:
    """Konfirmasi eksekusi dari ESP32 agar perintah tidak dieksekusi berulang"""
    global _last_command_sync_mono
    now = datetime.now(timezone.utc)
    try:
        doc_ref = _servo_ref()
        doc = doc_ref.get()
        if doc.exists:
            cur = doc.to_dict()
            if cur.get("command_id") == ack.command_id:
                doc_ref.update({
                    "status": ack.status,
                    "action": "none",
                    "completed_at": now,
                    "message": ack.message or "Perintah berhasil dieksekusi oleh ESP32"
                })
    except Exception as e:
        print(f"[DEVICE ACK COMMAND ERROR]: {e}")

    if _current_command.get("command_id") == ack.command_id:
        _current_command["status"] = ack.status
        _current_command["action"] = "none"
    _last_command_sync_mono = time.monotonic()

    return {"status": "success", "message": f"Perintah {ack.command_id} berhasil dikonfirmasi ({ack.status})"}
