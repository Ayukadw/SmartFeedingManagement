from typing import Optional
from pydantic import BaseModel, Field, field_validator


class SensorData(BaseModel):
    pond_type: str
    suhu: float
    do: float
    ph: float
    tds: float
    v_ph: float = 0.0
    v_tds: float = 0.0
    # --- TAMBAHAN VARIABEL FUZZY ---
    rule_aktif: str = "-"
    pakan_gram: float = 0.0
    lbl_suhu: str = "-"
    lbl_do: str = "-"
    lbl_ph: str = "-"
    lbl_tds: str = "-"


class DeviceTelemetryInput(BaseModel):
    """Payload telemetri sensor dari ESP32 Kolam A (kontrol) maupun Kolam B (adm)."""
    pond_type: str = Field(default="adm", description="adm (Kolam B) atau kontrol (Kolam A)")
    device_id: str = Field(default="esp32-smart-fisheriesB-01", min_length=3, max_length=64)
    suhu: float = Field(..., ge=0.0, le=60.0)
    do: float = Field(default=6.0, ge=0.0, le=25.0)
    ph: float = Field(..., ge=0.0, le=14.0)
    tds: float = Field(..., ge=0.0, le=10000.0)
    v_ph: float = Field(default=0.0, ge=0.0, le=5.0)
    v_tds: float = Field(default=0.0, ge=0.0, le=5.0)
    timestamp: Optional[str] = Field(default=None, description="ISO-8601 UTC opsional dari ESP32")
    source: str = Field(default="esp32_api", max_length=32)

    @field_validator("pond_type")
    @classmethod
    def normalize_pond_type(cls, v: str) -> str:
        clean = (v or "adm").strip().lower()
        if clean in ("kontrol", "kolam_a", "kolam-a", "a", "timer") or "kontrol" in clean or "kolam_a" in clean:
            return "kontrol"
        return "adm"
