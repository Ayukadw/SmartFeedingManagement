"""
Titik masuk aplikasi FastAPI: hanya inisialisasi app, CORS, dan registrasi router.

Jalankan:  uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
"""
from contextlib import asynccontextmanager
import time

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from app.core.config import settings
from app.core.firebase import sync_esp32_auth_secret
from app.routers import auth, sensor, calibration, feeding_log, sampling, command, device

SLOW_REQUEST_THRESHOLD_MS = 500.0


@asynccontextmanager
async def lifespan(_app: FastAPI):
    sync_esp32_auth_secret()
    yield


app = FastAPI(title=settings.APP_TITLE, lifespan=lifespan)

app.add_middleware(GZipMiddleware, minimum_size=500)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Process-Time-Ms", "Server-Timing"],
)


@app.middleware("http")
async def track_request_timing(request: Request, call_next):
    start = time.perf_counter()
    response = await call_next(request)
    elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)
    response.headers["X-Process-Time-Ms"] = str(elapsed_ms)
    response.headers["Server-Timing"] = f"app;dur={elapsed_ms}"
    if elapsed_ms >= SLOW_REQUEST_THRESHOLD_MS:
        print(f"[SLOW REQUEST] {request.method} {request.url.path} -> {response.status_code} ({elapsed_ms} ms)")
    return response

app.include_router(auth.router)
app.include_router(sensor.router)
app.include_router(calibration.router)
app.include_router(feeding_log.router)
app.include_router(sampling.router)
app.include_router(command.router)
app.include_router(device.router)
