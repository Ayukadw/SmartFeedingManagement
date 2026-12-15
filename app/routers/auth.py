from fastapi import APIRouter, HTTPException

from app.core.firebase import db, COL_SETTINGS, DOC_CALIBRATION
from app.schemas.auth import LoginRequest, LoginResponse
from app.services import auth_service

router = APIRouter(tags=["Health & Auth"])


@router.get("/api/health/gateway")
@router.get("/api/health/database")
def check_database_health():
    """Memeriksa konektivitas aktual ke Cloud Firestore (100% Firebase)."""
    try:
        db.collection(COL_SETTINGS).document(DOC_CALIBRATION).get(timeout=5.0)
        return {
            "status": "success",
            "database": "firestore",
            "message": "Backend terhubung ke Cloud Firestore (100% Firebase)!",
        }
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"Koneksi Cloud Firestore bermasalah: {e}")


@router.post("/api/auth/login", response_model=LoginResponse)
def login_admin(req: LoginRequest):
    """(Publik) Memverifikasi kredensial admin dan menerbitkan token akses JWT"""
    return auth_service.login_admin(req)
