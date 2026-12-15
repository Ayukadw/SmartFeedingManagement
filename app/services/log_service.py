"""
Logika pencatatan & pembacaan feeding log (Cloud Firestore: feeding_logs).
"""
import hashlib
import uuid
from datetime import datetime, timezone

from fastapi import HTTPException
from google.cloud import firestore as g_firestore

from app.core.firebase import db, COL_FEEDING_LOGS
from app.schemas.feeding_log import FeedingLog, FeedingLogUpdate, DeviceFeedingLogInput


def _new_event_id(event_id: str = None, pond_type: str = None, ts_input: str = None, ts_record: datetime = None) -> str:
    """
    Menentukan ID dokumen feeding log.

    - Jika perangkat mengirim `event_id`, gunakan apa adanya.
    - Jika perangkat mengirim `timestamp` (waktu servo bergerak), ID dibuat deterministik
      dari pond_type + timestamp, sehingga pengiriman ulang (retry / antrean offline ESP32)
      tidak menghasilkan dokumen duplikat — cukup menimpa dokumen yang sama.
    - Selain itu, buat ID acak.
    """
    if event_id:
        return event_id
    if ts_input and ts_record is not None:
        key = f"{(pond_type or '').lower()}|{ts_record.astimezone(timezone.utc).replace(microsecond=0).isoformat()}"
        return f"log-{hashlib.sha1(key.encode()).hexdigest()[:12]}"
    return f"log-{uuid.uuid4().hex[:12]}"


def _format_timestamp(ts):
    """Mengubah timestamp Firestore menjadi (string tampilan, string ISO-8601)"""
    ts_str = "-"
    ts_iso = None
    if ts:
        if hasattr(ts, "isoformat"):
            ts_iso = ts.isoformat()
            ts_str = ts.strftime("%d/%m/%Y %H:%M:%S")
        elif hasattr(ts, "to_datetime"):
            dt = ts.to_datetime()
            ts_iso = dt.isoformat()
            ts_str = dt.strftime("%d/%m/%Y %H:%M:%S")
        elif isinstance(ts, str):
            ts_iso = ts
            ts_str = ts
        else:
            ts_str = str(ts)
    return ts_str, ts_iso


def _serialize_log_doc(doc) -> dict:
    d = doc.to_dict() or {}
    ts_str, ts_iso = _format_timestamp(d.get("timestamp"))
    pond_type_label = "Perlakuan (ADM)" if d.get("pond_type") == "adm" else "Kontrol (Timer)"
    return {
        "key": ts_iso if ts_iso else doc.id,
        "id": doc.id,
        "timestamp": ts_str,
        "timestamp_iso": ts_iso,
        "pondType": pond_type_label,
        "suhu": round(float(d.get("suhu", 0.0)), 1),
        "do": round(float(d.get("do", 6.0)), 1),
        "ph": round(float(d.get("ph", 0.0)), 1),
        "tds": int(float(d.get("tds", 0.0))),
        "targetPakan": f"{d.get('target_pakan')}%" if d.get("pond_type") == "adm" else "-",
        "jumlahPakan": float(d.get("jumlah_pakan", 0.0)),
        "durasi": int(d.get("durasi_servo", 0)),
        "status": d.get("status", "Berhasil"),
    }


def list_feeding_logs_paginated(
    limit: int = 100,
    cursor: str = None,
    pond_type: str = None,
    status: str = None,
) -> dict:
    """
    Membaca riwayat feeding log dari Firestore secara bertahap (cursor pagination).
    Mendukung filter opsional `pond_type` ('adm'/'kontrol') dan `status` ('Berhasil'/'Gagal'),
    dengan fallback aman bila composite index Firestore belum dideploy.
    """
    safe_limit = max(1, min(int(limit or 100), 500))
    norm_pond = None
    if pond_type:
        low = pond_type.strip().lower()
        if low not in ("all", "semua"):
            norm_pond = "adm" if ("adm" in low or "perlakuan" in low) else "kontrol"
    norm_status = None
    if status and status.strip().lower() not in ("all", "semua"):
        norm_status = status.strip()

    col = db.collection(COL_FEEDING_LOGS)
    cursor_snap = None
    if cursor:
        try:
            snap = col.document(cursor).get()
            if snap.exists:
                cursor_snap = snap
        except Exception as ce:
            print(f"[FIRESTORE CURSOR LOOKUP ERROR]: {ce}")

    def _run_query(apply_filters: bool):
        q = col
        if apply_filters:
            if norm_pond:
                q = q.where("pond_type", "==", norm_pond)
            if norm_status:
                q = q.where("status", "==", norm_status)
        q = q.order_by("timestamp", direction=g_firestore.Query.DESCENDING)
        if cursor_snap is not None:
            q = q.start_after(cursor_snap)
        return list(q.limit(safe_limit + 1).stream())

    raw_docs = []
    client_filter_needed = False
    try:
        raw_docs = _run_query(apply_filters=bool(norm_pond or norm_status))
    except Exception as idx_err:
        if norm_pond or norm_status:
            print(f"[FIRESTORE LOG FILTER INDEX FALLBACK]: {idx_err}")
            try:
                raw_docs = _run_query(apply_filters=False)
                client_filter_needed = True
            except Exception as e:
                print(f"[FIRESTORE GET LOGS ERROR]: {e}")
        else:
            print(f"[FIRESTORE GET LOGS ERROR]: {idx_err}")

    if client_filter_needed:
        filtered_docs = []
        for doc in raw_docs:
            d = doc.to_dict() or {}
            if norm_pond and d.get("pond_type") != norm_pond:
                continue
            if norm_status and d.get("status", "Berhasil") != norm_status:
                continue
            filtered_docs.append(doc)
        has_more = len(raw_docs) > safe_limit
        page_docs = filtered_docs[:safe_limit]
        next_cursor = raw_docs[safe_limit - 1].id if (has_more and len(raw_docs) >= safe_limit) else None
    else:
        has_more = len(raw_docs) > safe_limit
        page_docs = raw_docs[:safe_limit]
        next_cursor = page_docs[-1].id if (has_more and page_docs) else None

    items = [_serialize_log_doc(doc) for doc in page_docs]
    return {
        "items": items,
        "pagination": {
            "limit": safe_limit,
            "count": len(items),
            "has_more": has_more,
            "next_cursor": next_cursor,
        },
    }


def list_feeding_logs(limit: int = 100) -> list:
    """Alias kompatibilitas: membaca daftar riwayat feeding log terbaru dari Firestore."""
    return list_feeding_logs_paginated(limit=limit)["items"]


def _resolve_timestamp(ts_input: str = None) -> datetime:
    """Mengonversi string timestamp ISO/RFC jika ada, atau menggunakan UTC saat ini"""
    if ts_input:
        try:
            parsed = datetime.fromisoformat(ts_input)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed
        except Exception:
            pass
    return datetime.now(timezone.utc)


def save_feeding_log(data: FeedingLog, caller: dict) -> str:
    """Menyimpan feeding log dari Admin Dashboard maupun ESP32. Mengembalikan event_id."""
    ts_record = _resolve_timestamp(data.timestamp)
    pond_type = "adm" if "adm" in data.pond_type.lower() else "kontrol"
    event_id = _new_event_id(data.event_id, pond_type, data.timestamp, ts_record)

    is_admin = caller.get("role") == "admin"
    source = "web-dashboard" if is_admin else "esp32"
    recorded_by = caller.get("sub", "admin" if is_admin else "esp32")

    try:
        db.collection(COL_FEEDING_LOGS).document(event_id).set({
            "event_id": event_id,
            "pond_type": pond_type,
            "target_pakan": float(data.target_pakan if data.target_pakan else 0.0),
            "jumlah_pakan": float(data.jumlah_pakan),
            "durasi_servo": int(data.durasi_servo),
            "status": data.status,
            "suhu": float(data.suhu),
            "do": float(data.do),
            "ph": float(data.ph),
            "tds": float(data.tds),
            "timestamp": ts_record,
            "source": source,
            "recorded_by": recorded_by
        })
    except Exception as e:
        print(f"[FIRESTORE ADD LOG ERROR]: {e}")
        raise HTTPException(status_code=500, detail=f"Gagal mencatat feeding log di Firestore: {e}")
    return event_id


def save_device_feeding_log(data: DeviceFeedingLogInput) -> str:
    """Menyimpan feeding log dari ESP32 terautentikasi. Mengembalikan event_id."""
    ts_record = _resolve_timestamp(data.timestamp)
    event_id = _new_event_id(data.event_id, data.pond_type, data.timestamp, ts_record)

    try:
        db.collection(COL_FEEDING_LOGS).document(event_id).set({
            "event_id": event_id,
            "pond_type": data.pond_type,
            "target_pakan": float(data.target_pakan or 0.0),
            "jumlah_pakan": float(data.jumlah_pakan),
            "durasi_servo": int(data.durasi_servo),
            "status": data.status,
            "suhu": float(data.suhu),
            "do": float(data.do),
            "ph": float(data.ph),
            "tds": float(data.tds),
            "timestamp": ts_record,
            "source": "esp32"
        })
    except Exception as e:
        print(f"[FIRESTORE DEVICE LOG ERROR]: {e}")
        raise HTTPException(status_code=500, detail=f"Gagal mencatat log perangkat di Firestore: {e}")
    return event_id


def update_feeding_log(log_id: str, data: FeedingLogUpdate, updated_by: str = "admin") -> dict:
    """Memperbarui dokumen feeding log di Firestore berdasarkan document ID."""
    doc_ref = db.collection(COL_FEEDING_LOGS).document(log_id)
    doc = doc_ref.get()
    if not doc.exists:
        raise HTTPException(status_code=404, detail=f"Feeding log '{log_id}' tidak ditemukan di Firestore.")

    updates = {"updated_at": datetime.now(timezone.utc), "updated_by": updated_by}
    if data.pond_type is not None:
        clean = data.pond_type.strip().lower()
        updates["pond_type"] = "adm" if ("adm" in clean or "perlakuan" in clean) else "kontrol"
    if data.jumlah_pakan is not None:
        updates["jumlah_pakan"] = float(data.jumlah_pakan)
    if data.target_pakan is not None:
        updates["target_pakan"] = float(data.target_pakan)
    if data.durasi_servo is not None:
        updates["durasi_servo"] = int(data.durasi_servo)
    if data.status is not None:
        updates["status"] = "Berhasil" if data.status.strip().lower() in ("berhasil", "sukses", "success") else "Gagal"
    if data.timestamp:
        updates["timestamp"] = _resolve_timestamp(data.timestamp)
    elif data.tanggal:
        # Simpan tanggal yang dipilih pada jam 12:00 WITA (04:00 UTC) agar konsisten di semua zona waktu
        updates["timestamp"] = _resolve_timestamp(f"{data.tanggal[:10]}T04:00:00+00:00")

    try:
        doc_ref.update(updates)
    except Exception as e:
        print(f"[FIRESTORE UPDATE LOG ERROR]: {e}")
        raise HTTPException(status_code=500, detail=f"Gagal memperbarui feeding log di Firestore: {e}")

    return {"status": "success", "id": log_id, "message": "Feeding log berhasil diperbarui di Firestore."}


def delete_feeding_log(log_id: str) -> dict:
    """Menghapus dokumen feeding log secara permanen dari Cloud Firestore."""
    doc_ref = db.collection(COL_FEEDING_LOGS).document(log_id)
    doc = doc_ref.get()
    if not doc.exists:
        raise HTTPException(status_code=404, detail=f"Feeding log '{log_id}' tidak ditemukan di Firestore.")

    try:
        doc_ref.delete()
    except Exception as e:
        print(f"[FIRESTORE DELETE LOG ERROR]: {e}")
        raise HTTPException(status_code=500, detail=f"Gagal menghapus feeding log dari Firestore: {e}")

    return {"status": "success", "id": log_id, "message": "Feeding log berhasil dihapus dari Firestore."}
