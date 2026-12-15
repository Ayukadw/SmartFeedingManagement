"""
Reproduksi Live 3 Bug Aktual dari System Integration Testing (SIT)
Smart Feeder Web Management (100% Cloud Firestore)

Cara menjalankan ulang secara mandiri:
    cd smart-feeder-backend_frb
    .\\venv\\Scripts\\python.exe -m pytest tests/test_sit_bugs.py -v --tb=short
"""
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from app.core.security import get_current_admin
from app.main import app
from app.services import fuzzy_service, log_service, sampling_service

client = TestClient(app)


def test_SIT_MON_04_fuzzy_tds_ekstrem_2100_ppm():
    """
    [ISS-MON-04 | Kode C]
    Saat TDS >= 2000 ppm (mis. 2100 ppm), kurva bahu kanan trapesium(tds, 1000, 1500, 1500, 2000)
    pada app/services/fuzzy_service.py baris 23 memiliki c=1500 != d=2000 sehingga mengembalikan 0.0.
    Akibatnya seluruh rule fuzzy tidak aktif (rule_aktif='-', pakan_gram=0.0 g).
    """
    actual = fuzzy_service.hitung_status_fuzzy(suhu=28.0, do_air=6.0, ph=7.2, tds=2100.0)
    print(f"\n[ACTUAL] hitung_status_fuzzy(28.0, 6.0, 7.2, 2100.0) => {actual}")

    assert actual["lbl_tds"] == "Tinggi", (
        f"TDS=2100 ppm seharusnya berlabel 'Tinggi', aktual: {actual['lbl_tds']!r} (hasil penuh: {actual})"
    )
    assert actual["rule_aktif"] != "-", (
        f"Rule fuzzy seharusnya tetap aktif pada TDS ekstrem 2100 ppm, aktual: {actual}"
    )
    assert actual["pakan_gram"] > 0, (
        f"Rekomendasi pakan seharusnya > 0 gram, aktual: {actual['pakan_gram']} g"
    )


def test_SIT_NFR_04_endpoint_command_clear_tolak_akses_anonim():
    """
    [ISS-SEC-01 | Kode A]
    POST /api/command/clear memakai get_caller_admin_or_device() pada app/core/security.py baris 90-107
    yang memiliki fallback anonim return {'sub': 'esp32-device', 'role': 'device'}.
    Permintaan tanpa Bearer Token maupun header X-Device-Key seharusnya ditolak (HTTP 401).
    """
    response = client.post("/api/command/clear")
    print(f"\n[ACTUAL] POST /api/command/clear (tanpa header auth) => HTTP {response.status_code} | body={response.json()}")

    assert response.status_code == 401, (
        f"Seharusnya ditolak dengan HTTP 401 Unauthorized tanpa kredensial, "
        f"aktual: HTTP {response.status_code} dengan body {response.json()}"
    )


def test_SIT_NFR_07_sampling_rentang_tanggal_sama_format_YYYY_MM_DD():
    """
    [ISS-TZ-01 | Kode C]
    _parse_range('YYYY-MM-DD', 'YYYY-MM-DD') pada app/services/sampling_service.py baris 37-47
    lolos datetime.fromisoformat() di Python 3.11+ sebagai datetime naive dengan t_start == t_end (00:00:00),
    sehingga blok +timedelta(days=1) UTC tidak pernah dieksekusi dan akumulasi feeding log hari tsb = 0 gram.
    """
    logs_resp = log_service.list_feeding_logs_paginated(limit=50)
    adm_logs = [
        item for item in logs_resp.get("items", [])
        if "adm" in str(item.get("pondType", "")).lower()
        and item.get("status") in ("Berhasil", "success", "SUCCESS", None)
        and item.get("timestamp_iso")
    ]
    sample_date = adm_logs[0]["timestamp_iso"][:10] if adm_logs else "2026-12-09"
    same_day_logs = [item for item in adm_logs if item["timestamp_iso"][:10] == sample_date]
    actual_grams_on_day = round(sum(float(item.get("jumlahPakan", 0.0)) for item in same_day_logs), 2)

    t_start, t_end = sampling_service._parse_range(sample_date, sample_date)
    print(f"\n[ACTUAL] Tanggal ADM nyata di Firestore : {sample_date} (ada {len(same_day_logs)} log ADM valid = {actual_grams_on_day} gram!)")
    print(f"[ACTUAL] _parse_range({sample_date!r}, {sample_date!r}) => t_start={t_start!r}, t_end={t_end!r}")

    # Uji juga lewat endpoint live POST /api/sampling (isolated override admin, aman tanpa tulis DB saat gagal)
    app.dependency_overrides[get_current_admin] = lambda: {"sub": "sit-pytest", "role": "admin"}
    try:
        payload = {
            "minggu_ke": 52,
            "kolam": "adm",
            "berat_awal": 1000.0,
            "berat_akhir": 1500.0,
            "tgl_mulai": sample_date,
            "tgl_akhir": sample_date,
        }
        resp = client.post("/api/sampling", json=payload)
        print(f"[ACTUAL] POST /api/sampling (tgl_mulai=tgl_akhir={sample_date}) => HTTP {resp.status_code} | body={resp.json()}")
    finally:
        app.dependency_overrides.pop(get_current_admin, None)
        # Jaga-jaga bila suatu saat test lolos (setelah bug diperbaiki), hapus dokumen uji minggu ke-52
        try:
            sampling_service.delete_sampling("fcr-m52-adm")
        except Exception:
            pass

    assert t_start.tzinfo is not None and t_end.tzinfo is not None, (
        f"t_start & t_end wajib timezone-aware UTC, aktual: t_start={t_start!r}, t_end={t_end!r} "
        f"(API POST /api/sampling gagal: HTTP {resp.status_code} {resp.json()})"
    )
    assert t_end > t_start, (
        f"Rentang 1 hari yang sama ({sample_date}) harus mencakup 24 jam penuh (t_end > t_start), "
        f"aktual: t_start={t_start!r} == t_end={t_end!r}"
    )
    assert resp.status_code == 200, (
        f"Seharusnya berhasil menghitung FCR dari feeding log tanggal {sample_date}, "
        f"aktual: HTTP {resp.status_code} {resp.json()}"
    )
