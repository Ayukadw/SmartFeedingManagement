from typing import Optional
from fastapi import APIRouter, Depends, Query

from app.core.security import get_caller_admin_or_device, get_current_admin
from app.schemas.feeding_log import FeedingLog, FeedingLogUpdate
from app.services import log_service, device_service

router = APIRouter(prefix="/api/feeding-log", tags=["Feeding Log"])


@router.get("")
def get_feeding_logs(
    limit: int = Query(default=100, ge=1, le=500, description="Jumlah maksimum log per halaman"),
    cursor: Optional[str] = Query(default=None, description="ID dokumen terakhir untuk halaman berikutnya"),
    pond_type: Optional[str] = Query(default=None, description="Filter opsional: adm | kontrol"),
    status: Optional[str] = Query(default=None, description="Filter opsional: Berhasil | Gagal"),
):
    """(Publik) Membaca riwayat feeding log dari Firestore secara bertahap (cursor pagination)"""
    page = log_service.list_feeding_logs_paginated(
        limit=limit,
        cursor=cursor,
        pond_type=pond_type,
        status=status,
    )
    return {
        "status": "success",
        "data": page["items"],
        "pagination": page["pagination"],
    }


@router.post("")
def add_feeding_log(data: FeedingLog, caller: dict = Depends(get_caller_admin_or_device)):
    """Pencatatan feeding log ke Firestore (dapat dipanggil Admin Dashboard React maupun perangkat ESP32)"""
    device_service.mark_device_seen()
    event_id = log_service.save_feeding_log(data, caller)
    return {"status": "success", "message": "Feeding log berhasil dicatat di Firestore", "id": event_id}


@router.put("/{log_id}")
def edit_feeding_log(log_id: str, data: FeedingLogUpdate, admin: dict = Depends(get_current_admin)):
    """(Admin) Memperbarui atribut feeding log di Cloud Firestore"""
    return log_service.update_feeding_log(log_id, data, updated_by=admin.get("sub", "admin"))


@router.delete("/{log_id}")
def remove_feeding_log(log_id: str, admin: dict = Depends(get_current_admin)):
    """(Admin) Menghapus feeding log secara permanen dari Cloud Firestore"""
    return log_service.delete_feeding_log(log_id)
