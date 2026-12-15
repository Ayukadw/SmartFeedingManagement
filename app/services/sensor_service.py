"""
Logika penyimpanan & pembacaan telemetry sensor 100% Cloud Firestore (Firebase):
- Dokumen ringkas terbaru : `sensor_latest/{pond_key}` (1 read untuk Dashboard/LandingPage)
- Bucket histori harian   : `sensor_history_daily/{pond_key}_{YYYY-MM-DD}` (1-2 reads untuk grafik 24 jam)
- Kalibrasi sensor dinamis, downsampling grafik, dan cache in-memory hemat kuota Spark Plan.
"""
import time
from datetime import datetime, timezone, timedelta

from fastapi import HTTPException

from app.core.config import settings
from app.core.firebase import db, COL_SENSOR_LATEST, COL_SENSOR_HISTORY_DAILY
from app.schemas.sensor import DeviceTelemetryInput
from app.services.calibration_service import CalibrationData, get_calibration_params
from app.services.fuzzy_service import hitung_status_fuzzy

# Cache in-memory untuk telemetry Firestore per kolam
_sensor_latest_cache = {}   # key: f"{pond_key}" -> {"timestamp": 0.0, "response": None}
_sensor_history_cache = {}  # key: f"{pond_key}_{hours}_{downsample}" -> {"timestamp": 0.0, "response": None}

EMPTY_HISTORY = {"suhu": [], "do": [], "ph": [], "tds": []}


def resolve_pond_dataset(pond_type: str = "adm") -> tuple[str, str]:
    """Menormalisasi pond_type menjadi ('kontrol'|'adm', identifier koleksi Firestore)."""
    clean = (pond_type or "adm").strip().lower()
    if clean in ("kontrol", "kolam_a", "kolam-a", "a", "timer") or "kontrol" in clean or "kolam_a" in clean:
        return "kontrol", "firestore:kontrol"
    return "adm", "firestore:adm"


def invalidate_sensor_cache(pond_type: str = None) -> None:
    """Menghapus cache telemetri agar data/kalibrasi baru langsung terlihat di dashboard & grafik."""
    if pond_type is None:
        _sensor_latest_cache.clear()
        _sensor_history_cache.clear()
        return

    pond_key, _ = resolve_pond_dataset(pond_type)
    _sensor_latest_cache.pop(pond_key, None)
    for k in [k for k in _sensor_history_cache if k.startswith(f"{pond_key}_")]:
        _sensor_history_cache.pop(k, None)


def _to_utc_datetime(ts) -> datetime:
    """Normalisasi timestamp Firestore / ISO string menjadi datetime UTC aware."""
    if hasattr(ts, "to_datetime"):
        dt = ts.to_datetime()
    elif isinstance(ts, datetime):
        dt = ts
    elif isinstance(ts, str) and ts.strip():
        try:
            dt = datetime.fromisoformat(ts.strip().replace("Z", "+00:00"))
        except Exception:
            dt = datetime.now(timezone.utc)
    else:
        dt = datetime.now(timezone.utc)

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def save_telemetry(data: DeviceTelemetryInput) -> dict:
    """
    Menyimpan telemetri sensor ESP32 ke Cloud Firestore (2 writes total):
    1. `sensor_latest/{pond_key}` untuk pembacaan cepat Dashboard/LandingPage.
    2. `sensor_history_daily/{pond_key}_{YYYY-MM-DD}` (map `readings.<key>`) untuk grafik historis hemat read.
    """
    pond_key, dataset_id = resolve_pond_dataset(data.pond_type)
    ts_dt = _to_utc_datetime(data.timestamp)
    ts_iso = ts_dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")
    date_key = ts_dt.strftime("%Y-%m-%d")
    point_key = "t" + ts_dt.strftime("%Y%m%dT%H%M%SZ")
    now = datetime.now(timezone.utc)

    point_payload = {
        "timestamp": ts_iso,
        "suhu": round(float(data.suhu), 2),
        "do": round(float(data.do), 2),
        "ph": round(float(data.ph), 2),
        "tds": round(float(data.tds), 1),
        "v_ph": round(float(data.v_ph), 4),
        "v_tds": round(float(data.v_tds), 4),
    }

    latest_doc = {
        **point_payload,
        "pond_type": pond_key,
        "device_id": data.device_id,
        "source": data.source or "esp32_api",
        "timestamp_dt": ts_dt,
        "updated_at": now,
    }

    bucket_id = f"{pond_key}_{date_key}"
    bucket_patch = {
        "pond_type": pond_key,
        "date": date_key,
        "updated_at": now,
        "readings": {
            point_key: point_payload,
        },
    }

    try:
        db.collection(COL_SENSOR_LATEST).document(pond_key).set(latest_doc)
        db.collection(COL_SENSOR_HISTORY_DAILY).document(bucket_id).set(bucket_patch, merge=True)
    except Exception as e:
        print(f"[FIRESTORE SAVE TELEMETRY ERROR ({pond_key})]: {e}")
        raise HTTPException(status_code=500, detail=f"Gagal menyimpan telemetri ke Cloud Firestore: {e}")

    invalidate_sensor_cache(pond_key)
    return {
        "pond_type": pond_key,
        "dataset_id": dataset_id,
        "bucket_id": bucket_id,
        "point_key": point_key,
        "timestamp": ts_iso,
    }


def hitung_kalibrasi_sensor(
    raw_suhu: float,
    v_ph: float,
    v_tds: float,
    cal: CalibrationData,
    fallback_ph: float = None,
    fallback_tds: float = None,
    pond_type: str = "adm",
):
    default_offset = 0.0 if pond_type == "kontrol" else 0.31
    offset_suhu = float(cal.offset_suhu) if cal and cal.offset_suhu is not None else default_offset

    # Estimasi suhu awal untuk kompensasi pH & TDS
    est_suhu = float(raw_suhu) if (raw_suhu is not None and raw_suhu > 0) else 25.0

    # 1. Hitung pH terkalibrasi dari v_ph (tegangan mentah probe pH)
    ph_kalibrasi = fallback_ph
    if v_ph is not None and v_ph > 0 and cal:
        ph_401 = float(cal.ph_401) if cal.ph_401 is not None else 1.4638
        ph_686 = float(cal.ph_686) if cal.ph_686 is not None else 1.7832
        ph_918 = float(cal.ph_918) if cal.ph_918 is not None else 1.9691

        faktor_suhu = (est_suhu + 273.15) / 298.15
        if v_ph < ph_686:
            if ph_686 != ph_401:
                slope_acid = ((6.86 - 4.01) / (ph_686 - ph_401)) * faktor_suhu
                ph_val = 6.86 + (slope_acid * (v_ph - ph_686))
            else:
                ph_val = 6.86
        else:
            if ph_918 != ph_686:
                slope_base = ((9.18 - 6.86) / (ph_918 - ph_686)) * faktor_suhu
                ph_val = 6.86 + (slope_base * (v_ph - ph_686))
            else:
                ph_val = 6.86
        ph_kalibrasi = round(max(0.0, min(14.0, ph_val)), 2)
    elif fallback_ph is not None:
        ph_kalibrasi = round(float(fallback_ph), 2)

    # 2. Hitung TDS terkalibrasi dari v_tds (tegangan mentah probe TDS)
    tds_kalibrasi = fallback_tds
    if v_tds is not None and v_tds > 0 and cal:
        tds_k = float(cal.tds_k) if cal.tds_k is not None else 1.0
        temp_coef = 1.0 + 0.02 * (est_suhu - 25.0)
        v_comp = v_tds / temp_coef if temp_coef != 0 else v_tds
        raw_tds = (133.42 * (v_comp ** 3)) - (255.86 * (v_comp ** 2)) + (857.39 * v_comp)
        tds_val = max(raw_tds * tds_k, 0.0)
        tds_kalibrasi = round(tds_val, 0)
    elif fallback_tds is not None:
        tds_k = float(cal.tds_k) if cal and cal.tds_k is not None else 1.0
        tds_kalibrasi = round(float(fallback_tds) * tds_k, 0)

    # 3. Deteksi apakah paket telemetri sudah dikalibrasi oleh ESP32 dengan parameter terbaru
    ph_synced = (
        fallback_ph is not None
        and ph_kalibrasi is not None
        and abs(float(fallback_ph) - float(ph_kalibrasi)) <= 0.15
    )
    tds_synced = (
        fallback_tds is not None
        and tds_kalibrasi is not None
        and abs(float(fallback_tds) - float(tds_kalibrasi)) <= 15.0
    )
    is_telemetry_synced = bool(ph_synced and tds_synced)

    # 4. Kalibrasi Suhu (DS18B20)
    if raw_suhu is not None and raw_suhu > 0:
        if is_telemetry_synced:
            suhu_kalibrasi = round(float(raw_suhu), 1)
        elif pond_type == "adm":
            suhu_kalibrasi = round((float(raw_suhu) - 0.31) + offset_suhu, 1)
        else:
            suhu_kalibrasi = round(float(raw_suhu) + offset_suhu, 1)
    else:
        suhu_kalibrasi = 25.0

    return suhu_kalibrasi, ph_kalibrasi, tds_kalibrasi


def get_latest_sensor(pond_type: str = "adm") -> dict:
    """Membaca telemetry terbaru dari Cloud Firestore (`sensor_latest/{pond_key}`) + kalibrasi & fuzzy."""
    pond_key, dataset_id = resolve_pond_dataset(pond_type)
    now_ts = time.time()
    cached = _sensor_latest_cache.get(pond_key)
    if cached and (now_ts - cached["timestamp"] < settings.SENSOR_LATEST_CACHE_TTL):
        return cached["response"]

    try:
        doc = db.collection(COL_SENSOR_LATEST).document(pond_key).get(timeout=8.0)
        if not doc.exists:
            if cached and cached.get("response"):
                return cached["response"]
            return {"status": "empty", "pond_type": pond_key, "dataset_id": dataset_id, "source": "firestore", "data": {}}

        latest = doc.to_dict() or {}
        raw_suhu = float(latest.get("suhu") or 0.0)
        raw_ph = float(latest.get("ph") or 0.0)
        raw_tds = float(latest.get("tds") or 0.0)
        v_ph = float(latest.get("v_ph") or 0.0)
        v_tds = float(latest.get("v_tds") or 0.0)
        do_val = float(latest.get("do") if latest.get("do") is not None else 6.0)

        ts_raw = latest.get("timestamp") or latest.get("timestamp_dt")
        ts_iso = _to_utc_datetime(ts_raw).replace(microsecond=0).isoformat().replace("+00:00", "Z") if ts_raw else None

        cal = get_calibration_params(pond_key)
        suhu, ph, tds = hitung_kalibrasi_sensor(
            raw_suhu, v_ph, v_tds, cal, fallback_ph=raw_ph, fallback_tds=raw_tds, pond_type=pond_key
        )
        is_telemetry_synced = bool(
            abs(float(raw_ph) - float(ph)) <= 0.15 and abs(float(raw_tds) - float(tds)) <= 15.0
        )

        fuzzy_info = hitung_status_fuzzy(suhu, do_val, ph, tds)

        result = {
            "pond_type": pond_key,
            "dataset_id": dataset_id,
            "source": "firestore",
            "device_id": latest.get("device_id"),
            "timestamp": ts_iso,
            "suhu": suhu,
            "do": do_val,
            "ph": ph,
            "tds": tds,
            "v_ph": v_ph,
            "v_tds": v_tds,
            "raw_suhu": round(raw_suhu, 2),
            "raw_ph": round(raw_ph, 2),
            "raw_tds": round(raw_tds, 0),
            "is_telemetry_synced": is_telemetry_synced,
            "feeder_g_per_s": cal.feeder_g_per_s,
            **fuzzy_info,
        }

        resp_data = {"status": "success", "pond_type": pond_key, "dataset_id": dataset_id, "source": "firestore", "data": result}
        _sensor_latest_cache[pond_key] = {"timestamp": time.time(), "response": resp_data}
        return resp_data
    except Exception as e:
        print(f"[FIRESTORE SENSOR LATEST ERROR ({pond_key})]: {e}")
        if cached and cached.get("response"):
            return cached["response"]
        return {"status": "error", "pond_type": pond_key, "dataset_id": dataset_id, "source": "firestore", "message": str(e), "data": {}}


def _fetch_raw_history_from_firestore(hours: int, pond_key: str) -> list:
    """
    Mengambil titik telemetri dari dokumen bucket harian `sensor_history_daily/{pond_key}_{YYYY-MM-DD}`.
    Mengembalikan list terurut ascending (lama -> baru).
    """
    safe_hours = max(1, min(int(hours or 24), 24 * 31))
    now_utc = datetime.now(timezone.utc)
    cutoff = now_utc - timedelta(hours=safe_hours)

    # Kumpulkan daftar tanggal UTC yang tercakup dalam rentang [cutoff, now_utc]
    date_keys = []
    cursor_date = cutoff.date()
    end_date = now_utc.date()
    while cursor_date <= end_date:
        date_keys.append(cursor_date.strftime("%Y-%m-%d"))
        cursor_date += timedelta(days=1)

    col = db.collection(COL_SENSOR_HISTORY_DAILY)
    doc_refs = [col.document(f"{pond_key}_{dk}") for dk in date_keys]
    if not doc_refs:
        return []

    collected = []
    for snap in db.get_all(doc_refs):
        if not snap.exists:
            continue
        bucket = snap.to_dict() or {}
        readings_map = bucket.get("readings") or {}
        if not isinstance(readings_map, dict):
            continue
        for _, pt in readings_map.items():
            if not isinstance(pt, dict):
                continue
            ts_str = pt.get("timestamp")
            if not ts_str:
                continue
            ts_dt = _to_utc_datetime(ts_str)
            if ts_dt < cutoff:
                continue
            collected.append((ts_dt, pt))

    collected.sort(key=lambda pair: pair[0])
    return [pt for _, pt in collected]


def _calibrate_items(all_raw_items: list, pond_type: str = "adm") -> list:
    """Kalibrasi setiap raw item sesuai parameter kalibrasi kolam yang diminta."""
    cal = get_calibration_params(pond_type)
    calibrated_raw_items = []
    for it in all_raw_items:
        it_suhu = float(it["suhu"]) if it.get("suhu") is not None else 0.0
        it_v_ph = float(it.get("v_ph", 0.0)) if it.get("v_ph") is not None else 0.0
        it_v_tds = float(it.get("v_tds", 0.0)) if it.get("v_tds") is not None else 0.0
        it_ph = float(it["ph"]) if it.get("ph") is not None else 0.0
        it_tds = float(it["tds"]) if it.get("tds") is not None else 0.0

        c_suhu, c_ph, c_tds = hitung_kalibrasi_sensor(
            it_suhu, it_v_ph, it_v_tds, cal, fallback_ph=it_ph, fallback_tds=it_tds, pond_type=pond_type
        )

        new_it = dict(it)
        new_it["suhu"] = c_suhu
        new_it["ph"] = c_ph
        new_it["tds"] = c_tds
        calibrated_raw_items.append(new_it)
    return calibrated_raw_items


def _downsample(all_raw_items: list, latest_item_raw: dict) -> list:
    """Merata-ratakan titik data per bucket menit agar grafik ringan (>200 titik)."""
    try:
        t_first = _to_utc_datetime(all_raw_items[0]["timestamp"])
        t_last = _to_utc_datetime(all_raw_items[-1]["timestamp"])
        span_minutes = (t_last - t_first).total_seconds() / 60.0
    except Exception:
        span_minutes = 180

    if span_minutes > 720:
        bucket_min = 5
    elif span_minutes > 240:
        bucket_min = 2
    else:
        bucket_min = 1

    buckets = {}
    for it in all_raw_items:
        ts_str = it.get("timestamp")
        if not ts_str:
            continue
        try:
            dt = _to_utc_datetime(ts_str)
            minute_rounded = (dt.minute // bucket_min) * bucket_min
            b_dt = dt.replace(minute=minute_rounded, second=0, microsecond=0)
            b_key = b_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        except Exception:
            b_key = ts_str

        if b_key not in buckets:
            buckets[b_key] = {"suhu": [], "do": [], "ph": [], "tds": []}
        if it.get("suhu") is not None:
            buckets[b_key]["suhu"].append(float(it["suhu"]))
        if it.get("do") is not None:
            buckets[b_key]["do"].append(float(it["do"]))
        if it.get("ph") is not None:
            buckets[b_key]["ph"].append(float(it["ph"]))
        if it.get("tds") is not None:
            buckets[b_key]["tds"].append(float(it["tds"]))

    sampled = []
    for b_key, vals in sorted(buckets.items()):
        sampled.append({
            "timestamp": b_key,
            "suhu": round(sum(vals["suhu"]) / len(vals["suhu"]), 2) if vals["suhu"] else None,
            "do": round(sum(vals["do"]) / len(vals["do"]), 2) if vals["do"] else 6.0,
            "ph": round(sum(vals["ph"]) / len(vals["ph"]), 2) if vals["ph"] else None,
            "tds": round(sum(vals["tds"]) / len(vals["tds"]), 2) if vals["tds"] else None,
        })

    if sampled and latest_item_raw.get("timestamp") != sampled[-1]["timestamp"]:
        sampled.append({
            "timestamp": latest_item_raw.get("timestamp"),
            "suhu": round(float(latest_item_raw.get("suhu", 0)), 2) if latest_item_raw.get("suhu") is not None else None,
            "do": round(float(latest_item_raw.get("do", 6.0)), 2) if latest_item_raw.get("do") is not None else 6.0,
            "ph": round(float(latest_item_raw.get("ph", 0)), 2) if latest_item_raw.get("ph") is not None else None,
            "tds": round(float(latest_item_raw.get("tds", 0)), 2) if latest_item_raw.get("tds") is not None else None,
        })
    return sampled


def get_sensor_history(pond_type: str, hours: int = 24, downsample: bool = True) -> dict:
    """Membaca riwayat kualitas air terkalibrasi dari Cloud Firestore untuk grafik dashboard/analisis."""
    pond_key, dataset_id = resolve_pond_dataset(pond_type)
    cache_key = f"{pond_key}_{hours}_{downsample}"
    now_ts = time.time()
    cached = _sensor_history_cache.get(cache_key)
    if cached and (now_ts - cached["timestamp"] < settings.SENSOR_HISTORY_CACHE_TTL):
        return cached["response"]

    try:
        all_raw_items = _fetch_raw_history_from_firestore(hours, pond_key=pond_key)
        if not all_raw_items:
            return {"status": "success", "pond_type": pond_key, "dataset_id": dataset_id, "source": "firestore", "data": {k: [] for k in EMPTY_HISTORY}}

        all_raw_items = _calibrate_items(all_raw_items, pond_type=pond_key)
        latest_item_raw = all_raw_items[-1]

        processed_items = all_raw_items
        if downsample and len(all_raw_items) > 200:
            processed_items = _downsample(all_raw_items, latest_item_raw)

        history_data = {"suhu": [], "do": [], "ph": [], "tds": []}
        for item in processed_items:
            ts = item.get("timestamp")
            if not ts:
                continue
            if item.get("suhu") is not None:
                history_data["suhu"].append({"time": ts, "value": round(float(item["suhu"]), 2)})
            if item.get("ph") is not None:
                history_data["ph"].append({"time": ts, "value": round(float(item["ph"]), 2)})
            if item.get("tds") is not None:
                history_data["tds"].append({"time": ts, "value": round(float(item["tds"]), 2)})
            do_point = float(item["do"]) if item.get("do") is not None else 6.0
            history_data["do"].append({"time": ts, "value": round(do_point, 2)})

        resp_data = {"status": "success", "pond_type": pond_key, "dataset_id": dataset_id, "source": "firestore", "data": history_data}
        _sensor_history_cache[cache_key] = {"timestamp": time.time(), "response": resp_data}
        return resp_data
    except Exception as e:
        print(f"[FIRESTORE SENSOR HISTORY ERROR ({pond_key})]: {e}")
        if cached:
            return cached["response"]
        return {"status": "error", "pond_type": pond_key, "dataset_id": dataset_id, "source": "firestore", "message": str(e), "data": {k: [] for k in EMPTY_HISTORY}}
