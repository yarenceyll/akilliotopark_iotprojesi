"""FastAPI servisi: görüntü -> tespit -> OCR -> whitelist -> bariyer -> log.

Çalıştırma:  uvicorn main:app --host 0.0.0.0 --port 8000 --reload
Swagger:     http://localhost:8000/docs
"""
import time
from datetime import datetime

from fastapi import BackgroundTasks, FastAPI, File, HTTPException, UploadFile

import db
import hardware
import vision
from config import CAPACITY, COOLDOWN_SEC

app = FastAPI(title="Akıllı Otopark - Görüntü İşleme ve Backend")


@app.on_event("startup")
def startup():
    db.init_db()


def _close_later():
    time.sleep(4)               # araç geçsin
    hardware.close_barrier()


def _decide_entry(image_bytes: bytes, bg: BackgroundTasks) -> dict:
    res = vision.read_plate(image_bytes)
    plate, conf = res["plate"], res["confidence"]
    inside = db.inside_plates()
    occ = len(inside)

    if plate is None:
        db.log_event("unreadable", None, None, conf, occ)
        bg.add_task(hardware.deny)
        return {"result": "unreadable", "plate": None, "raw_ocr": res.get("raw"),
                "method": res["method"], "confidence": conf, "occupancy": occ}

    wl = [p["plate"] for p in db.list_plates()]
    # düzeltilmiş metin ve ham OCR metniyle dene (il kodu düzeltmesi bazen yanlış çevirir)
    matched = vision.match_whitelist(plate, wl) or vision.match_whitelist(res.get("raw") or "", wl)

    if matched is None:
        db.log_event("denied", plate, None, conf, occ)
        bg.add_task(hardware.deny)
        return {"result": "denied", "reason": "kayıtsız plaka", "plate": plate,
                "confidence": conf, "occupancy": occ}

    last = db.last_event_time(matched)
    if last and (datetime.now() - last).total_seconds() < COOLDOWN_SEC:
        return {"result": "ignored", "reason": "çift okuma (cooldown)", "plate": matched,
                "occupancy": occ}

    if matched in inside:
        bg.add_task(hardware.deny)
        return {"result": "denied", "reason": "araç zaten içeride", "plate": matched,
                "occupancy": occ}

    if occ >= CAPACITY:
        db.log_event("full", plate, matched, conf, occ)
        bg.add_task(hardware.deny)
        return {"result": "full", "reason": "otopark dolu", "plate": matched, "occupancy": occ}

    if not hardware.open_barrier():
        raise HTTPException(502, "Bariyer komutu gönderilemedi (ESP32 erişilemiyor?)")
    db.log_event("entry", plate, matched, conf, occ + 1)
    bg.add_task(_close_later)
    return {"result": "entry", "plate": matched, "read_as": plate, "confidence": conf,
            "method": res["method"], "occupancy": occ + 1}


@app.post("/entry")
def entry_from_camera(bg: BackgroundTasks):
    """Kameradan (ESP32 veya mock) görüntü çek ve giriş kararı ver."""
    img = hardware.capture_image()
    if img is None:
        raise HTTPException(502, "Kameradan görüntü alınamadı")
    return _decide_entry(img, bg)


@app.post("/entry/upload")
async def entry_from_upload(bg: BackgroundTasks, file: UploadFile = File(...)):
    """Test için: elle fotoğraf yükleyerek giriş dene (ESP32 gerekmez)."""
    return _decide_entry(await file.read(), bg)


@app.post("/exit")
def exit_vehicle(plate: str, bg: BackgroundTasks):
    """Çıkış simülasyonu (panelden buton). Plaka içeride olanlardan biri olmalı."""
    plate = vision.normalize(plate)
    inside = db.inside_plates()
    if plate not in inside:
        raise HTTPException(404, f"{plate} içeride görünmüyor")
    hardware.open_barrier()
    db.log_event("exit", plate, plate, None, len(inside) - 1)
    bg.add_task(_close_later)
    return {"result": "exit", "plate": plate, "occupancy": len(inside) - 1}


@app.get("/status")
def status():
    inside = sorted(db.inside_plates())
    return {"occupancy": len(inside), "capacity": CAPACITY,
            "free": CAPACITY - len(inside), "inside": inside}


@app.get("/logs")
def logs(limit: int = 20):
    return db.recent_logs(limit)


@app.get("/plates")
def get_plates():
    return db.list_plates()


@app.post("/plates")
def add_plate(plate: str, owner: str = ""):
    p = vision.normalize(plate)
    if not db.add_plate(p, owner):
        raise HTTPException(409, "Plaka zaten kayıtlı")
    return {"added": p}


@app.delete("/plates/{plate}")
def remove_plate(plate: str):
    if not db.remove_plate(vision.normalize(plate)):
        raise HTTPException(404, "Plaka bulunamadı")
    return {"removed": plate}
