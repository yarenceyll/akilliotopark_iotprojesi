"""FastAPI servisi: görüntü -> tespit -> OCR -> whitelist -> bariyer -> log.

Çalıştırma:  uvicorn main:app --host 0.0.0.0 --port 8000
Swagger:     http://localhost:8000/docs
Not: Otomatik tarama bu dosyada yerleşiktir; ayrıca auto_entry.py çalıştırmayın.
"""
import threading
import time
from datetime import datetime
from typing import Optional

import cv2
import numpy as np
import requests
from fastapi import BackgroundTasks, FastAPI, File, HTTPException, UploadFile

import config
import db
import hardware
import vision
from config import CAPACITY, COOLDOWN_SEC

# --- Otomatik tarama ayarları ---
AUTO_SCAN_ENABLED = True        # Sunucu açıldığında otomatik tarama başlar
AUTO_SCAN_INTERVAL_SEC = 1.5    # Kamera tarama aralığı (hız ve CPU yükü dengesi)
USE_IR_FOR_ENTRY = False        # True: IR sensör girişteyse yalnızca araç algılanınca görüntü alınır
AUTO_POST_ENTRY_PAUSE_SEC = 8.0 # Giriş sonrası aracın geçmesi ve bariyerin kapanması için bekleme
AUTO_DENY_COOLDOWN_SEC = 6.0    # Ret durumunda buzzerın art arda çalmasını önleyen bekleme
DENY_CONFIRM_COUNT = 2          # Kayıtsız plakanın reddi için gereken ardışık kare sayısı
STATIC_DIFF_THRESHOLD = 5.5     # Görüntü farkı bunun altındaysa sahne değişmemiş sayılır ve OCR atlanabilir
REENTRY_MIN_SEC = 60.0          # İçeride görünen plaka bu süreden sonra tekrar gelirse çıkışı kaydedilmemiş sayılır ve girişe izin verilir
STATIC_MAX_RETRIES = 2         # Değişmeyen sahnede OCR atlanmadan önceki okuma denemesi sayısı

# None ise ESP32 adresi config.py veya hardware.py içinden alınır.
# Farklı bir adres gerekiyorsa buraya yazılabilir, örnek: "http://192.168.1.50"
ESP32_STATUS_URL: Optional[str] = None

app = FastAPI(title="Akıllı Otopark - Görüntü İşleme ve Backend")

_entry_lock = threading.Lock()
_vision_lock = threading.Lock()
_stop_event = threading.Event()
_auto_thread: Optional[threading.Thread] = None
_http = requests.Session()

_auto_state = {
    "enabled": AUTO_SCAN_ENABLED,
    "running": False,
    "esp32_url": None,
    "last_scan_at": None,
    "last_result": None,
    "last_exit_count": None,
}


def _resolve_esp32_base_url() -> Optional[str]:
    """ESP32-CAM temel URL'sini bulur."""
    if ESP32_STATUS_URL:
        return ESP32_STATUS_URL.rstrip("/")

    for module in (config, hardware):
        for attr in ("ESP32_URL", "ESP32_BASE_URL", "ESP32_IP", "ESP_URL", "CAM_URL", "BASE_URL"):
            val = getattr(module, attr, None)
            if isinstance(val, str) and val.strip():
                url = val.strip().rstrip("/")
                if not url.startswith("http"):
                    url = f"http://{url}"
                return url
    return None


def _get_esp32_status() -> Optional[dict]:
    """ESP32-CAM /status JSON verisini okur."""
    base_url = _auto_state["esp32_url"] or _resolve_esp32_base_url()
    if not base_url:
        return None
    _auto_state["esp32_url"] = base_url
    try:
        resp = _http.get(f"{base_url}/status", timeout=1.5)
        if resp.status_code == 200:
            return resp.json()
    except requests.RequestException:
        pass
    return None


def _frame_signature(image_bytes: bytes) -> Optional[np.ndarray]:
    """Boş/sabit sahneyi ~1 ms içinde tespit etmek için küçük gri özet çıkarır."""
    arr = np.frombuffer(image_bytes, np.uint8)
    gray = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)
    if gray is None:
        return None
    return cv2.GaussianBlur(cv2.resize(gray, (120, 90)), (5, 5), 0).astype(np.float32)


def _warmup_models():
    """İlk araçta gecikme olmaması için YOLO ve OCR modellerini önceden yükler."""
    t0 = time.perf_counter()
    with _vision_lock:
        if hasattr(vision, "warmup"):
            vision.warmup()
        else:
            vision._get_yolo()
            vision._get_ocr()
    print(f"[AUTO] Yapay zeka modelleri hazır ({(time.perf_counter() - t0):.1f} sn).", flush=True)


def _run_in_background(bg: Optional[BackgroundTasks], fn, *args):
    if bg is not None:
        bg.add_task(fn, *args)
    else:
        threading.Thread(target=fn, args=args, daemon=True).start()


def _close_later():
    time.sleep(4)  # aracın geçmesi için bekle
    hardware.close_barrier()


def _sync_ir_exits(esp_status: dict):
    """ESP32 IR sensöründen gelen exit_count artışını veritabanına işler."""
    exit_count = esp_status.get("exit_count")
    if exit_count is None:
        return

    prev = _auto_state["last_exit_count"]
    if prev is None or exit_count < prev:
        _auto_state["last_exit_count"] = exit_count
        return

    delta = exit_count - prev
    if delta <= 0:
        return

    _auto_state["last_exit_count"] = exit_count
    with _entry_lock:
        for _ in range(delta):
            inside_list = list(db.inside_plates())
            if not inside_list:
                print("[AUTO-EXIT] IR çıkışı algılandı ancak veritabanında içeride araç yok.", flush=True)
                break
            # Çıkışta plaka okunmadığı için en uzun süredir içeride olan araç çıkmış sayılır
            exiting_plate = min(inside_list, key=lambda p: db.last_event_time(p) or datetime.min)
            new_occ = max(0, len(inside_list) - 1)
            db.log_event("exit", exiting_plate, exiting_plate, None, new_occ)
            print(f"[AUTO-EXIT] IR çıkışı işlendi: {exiting_plate} -> yeni doluluk: {new_occ}", flush=True)


def _decide_entry(
    image_bytes: bytes,
    bg: Optional[BackgroundTasks] = None,
    auto: bool = False,
    allow_deny_action: bool = True,
) -> dict:
    # OCR uzun sürdüğü için veritabanı kilidinin dışında, ayrı _vision_lock altında çalışır
    with _vision_lock:
        res = vision.read_plate(image_bytes)

    plate, conf = res["plate"], res["confidence"]

    with _entry_lock:
        inside = db.inside_plates()
        occ = len(inside)

        if plate is None:
            if not auto:
                db.log_event("unreadable", None, None, conf, occ)
                _run_in_background(bg, hardware.deny)
            return {
                "result": "unreadable",
                "plate": None,
                "raw_ocr": res.get("raw"),
                "method": res["method"],
                "confidence": conf,
                "occupancy": occ,
            }

        wl = [p["plate"] for p in db.list_plates()]
        matched = vision.match_whitelist(plate, wl) or vision.match_whitelist(res.get("raw") or "", wl)

        if matched is None:
            if not auto or allow_deny_action:
                db.log_event("denied", plate, None, conf, occ)
                _run_in_background(bg, hardware.deny)
                return {
                    "result": "denied",
                    "reason": "kayıtsız plaka",
                    "plate": plate,
                    "confidence": conf,
                    "occupancy": occ,
                }
            return {
                "result": "denied_pending",
                "reason": "kayıtsız plaka (ikinci kare onayı bekleniyor)",
                "plate": plate,
                "confidence": conf,
                "occupancy": occ,
            }

        last = db.last_event_time(matched)
        if last and (datetime.now() - last).total_seconds() < COOLDOWN_SEC:
            return {
                "result": "ignored",
                "reason": "çift okuma (cooldown)",
                "plate": matched,
                "occupancy": occ,
            }

        if matched in inside and (not last or (datetime.now() - last).total_seconds() >= REENTRY_MIN_SEC):
            # Çıkışı kaydedilmemiş araç: eski kaydı kapat ve girişe izin ver
            db.log_event("exit", matched, matched, None, occ - 1)
            print(f"[GIRIS] {matched} içeride görünüyordu, çıkışı kaydedilmemiş sayıldı.", flush=True)
            inside = db.inside_plates()
            occ = len(inside)

        if matched in inside:
            if not auto or allow_deny_action:
                _run_in_background(bg, hardware.deny)
            return {
                "result": "denied",
                "reason": "araç zaten içeride",
                "plate": matched,
                "occupancy": occ,
            }

        if occ >= CAPACITY:
            if not auto or allow_deny_action:
                db.log_event("full", plate, matched, conf, occ)
                _run_in_background(bg, hardware.deny)
            return {
                "result": "full",
                "reason": "otopark dolu",
                "plate": matched,
                "occupancy": occ,
            }

        if not hardware.open_barrier():
            if auto:
                return {"result": "hardware_error", "plate": matched, "occupancy": occ}
            raise HTTPException(502, "Bariyer komutu gönderilemedi (ESP32 erişilemiyor?)")

        db.log_event("entry", plate, matched, conf, occ + 1)
        _run_in_background(bg, _close_later)
        return {
            "result": "entry",
            "plate": matched,
            "read_as": plate,
            "confidence": conf,
            "method": res["method"],
            "occupancy": occ + 1,
        }


def _auto_scan_loop():
    """Arka planda çalışan hızlı otomatik giriş tarama ve IR çıkış takip döngüsü."""
    _auto_state["running"] = True
    _warmup_models()

    pause_until = 0.0
    deny_cooldown_until = 0.0
    pending_denied_plate: Optional[str] = None
    pending_denied_count = 0

    last_sig: Optional[np.ndarray] = None
    static_unreadable_count = 0

    print("[AUTO] Otomatik giriş taraması başlatıldı.", flush=True)
    if not _resolve_esp32_base_url():
        print("[AUTO] Not: ESP32 URL otomatik bulunamadı; ESP32_STATUS_URL tanımlayın.", flush=True)

    while not _stop_event.is_set():
        next_wait = AUTO_SCAN_INTERVAL_SEC
        try:
            esp_status = _get_esp32_status()
            if esp_status:
                _sync_ir_exits(esp_status)

            if not _auto_state["enabled"]:
                _stop_event.wait(AUTO_SCAN_INTERVAL_SEC)
                continue

            now = time.time()
            # Bariyer açıkken veya giriş sonrası bekleme süresinde görüntü alınmaz
            if (esp_status and esp_status.get("barrier") == "open") or now < pause_until:
                pending_denied_plate = None
                pending_denied_count = 0
                last_sig = None
                static_unreadable_count = 0
                _stop_event.wait(0.6)
                continue

            # Giriş IR modu açıksa araç algılanana kadar görüntü alınmaz
            if USE_IR_FOR_ENTRY and esp_status and not esp_status.get("car_detected", False):
                pending_denied_plate = None
                pending_denied_count = 0
                last_sig = None
                static_unreadable_count = 0
                _stop_event.wait(0.3)
                continue

            # 1) Kameradan görüntü al
            t0 = time.perf_counter()
            img = hardware.capture_image()
            if not img:
                _stop_event.wait(AUTO_SCAN_INTERVAL_SEC)
                continue
            t_cap = (time.perf_counter() - t0) * 1000

            # 2) Sahne değişmediyse ve son kareler okunamadıysa OCR'ı atla (CPU tasarrufu)
            sig = _frame_signature(img)
            if sig is not None and last_sig is not None and pending_denied_count == 0:
                frame_diff = float(np.mean(np.abs(sig - last_sig)))
                if frame_diff < STATIC_DIFF_THRESHOLD and static_unreadable_count >= STATIC_MAX_RETRIES:
                    _stop_event.wait(AUTO_SCAN_INTERVAL_SEC)
                    continue
                if frame_diff >= STATIC_DIFF_THRESHOLD:
                    static_unreadable_count = 0
            last_sig = sig

            # 3) Plaka okuma ve karar
            t1 = time.perf_counter()
            can_deny = now >= deny_cooldown_until
            outcome = _decide_entry(
                img,
                bg=None,
                auto=True,
                allow_deny_action=False,
            )
            t_ai = (time.perf_counter() - t1) * 1000

            _auto_state["last_scan_at"] = datetime.now().isoformat(timespec="seconds")
            _auto_state["last_result"] = outcome

            res_type = outcome.get("result")
            print(
                f"[AUTO-SCAN] {res_type} | plate={outcome.get('plate')} | "
                f"raw={outcome.get('raw_ocr')} | conf={outcome.get('confidence', 0):.2f} | "
                f"çekim={t_cap:.0f}ms | AI={t_ai:.0f}ms",
                flush=True,
            )

            if res_type == "entry":
                print(f"[AUTO-ENTRY] ONAY: {outcome['plate']} -> bariyer açıldı (doluluk: {outcome['occupancy']})", flush=True)
                pause_until = time.time() + AUTO_POST_ENTRY_PAUSE_SEC
                pending_denied_plate = None
                pending_denied_count = 0
                static_unreadable_count = 0
                last_sig = None

            elif res_type == "denied_pending":
                static_unreadable_count = 0
                plate = outcome.get("plate")
                if plate and plate == pending_denied_plate:
                    pending_denied_count += 1
                else:
                    pending_denied_plate = plate
                    pending_denied_count = 1

                if pending_denied_count >= DENY_CONFIRM_COUNT and can_deny:
                    with _entry_lock:
                        occ = len(db.inside_plates())
                        db.log_event("denied", plate, None, outcome.get("confidence"), occ)
                    _run_in_background(None, hardware.deny)
                    print(f"[AUTO-ENTRY] RED (kayıtsız): {plate}", flush=True)
                    deny_cooldown_until = time.time() + AUTO_DENY_COOLDOWN_SEC
                    pending_denied_plate = None
                    pending_denied_count = 0
                else:
                    # Onay karesini kısa aralıkla al
                    next_wait = 0.4

            elif res_type in ("denied", "full"):
                static_unreadable_count = 0
                pending_denied_plate = None
                pending_denied_count = 0
                if can_deny:
                    if res_type == "full":
                        with _entry_lock:
                            occ = len(db.inside_plates())
                            db.log_event("full", outcome.get("plate"), outcome.get("plate"), outcome.get("confidence"), occ)
                    _run_in_background(None, hardware.deny)
                    print(f"[AUTO-ENTRY] RED ({outcome.get('reason')}): {outcome.get('plate')}", flush=True)
                    deny_cooldown_until = time.time() + AUTO_DENY_COOLDOWN_SEC

            else:
                # unreadable veya ignored
                pending_denied_plate = None
                pending_denied_count = 0
                if res_type == "unreadable":
                    static_unreadable_count += 1

        except Exception as exc:
            print(f"[AUTO-HATA] Tarama döngüsü hatası: {exc}", flush=True)

        _stop_event.wait(next_wait)

    _auto_state["running"] = False
    print("[AUTO] Otomatik tarama durduruldu.", flush=True)


@app.on_event("startup")
def startup():
    global _auto_thread
    db.init_db()
    _stop_event.clear()
    _auto_thread = threading.Thread(target=_auto_scan_loop, name="auto-scan-loop", daemon=True)
    _auto_thread.start()


@app.on_event("shutdown")
def shutdown():
    _stop_event.set()


@app.get("/auto")
def get_auto_status():
    """Otomatik kamera taraması ve IR çıkış takip durumunu gösterir."""
    return _auto_state


@app.post("/auto")
def set_auto_status(enabled: bool):
    """Otomatik giriş taramasını canlı olarak açar veya kapatır."""
    _auto_state["enabled"] = enabled
    return {"enabled": _auto_state["enabled"]}


@app.post("/entry")
def entry_from_camera(bg: BackgroundTasks):
    """Kameradan (ESP32 veya mock) görüntü alır ve giriş kararı verir."""
    img = hardware.capture_image()
    if img is None:
        raise HTTPException(502, "Kameradan görüntü alınamadı")
    return _decide_entry(img, bg, auto=False)


@app.post("/entry/upload")
def entry_from_upload(bg: BackgroundTasks, file: UploadFile = File(...)):
    """Test amaçlı: yüklenen fotoğrafla giriş kararı verir (ESP32 gerekmez).
    Senkron (def) tanımlıdır; böylece uzun süren OCR diğer istekleri engellemez."""
    return _decide_entry(file.file.read(), bg, auto=False)


@app.post("/exit")
def exit_vehicle(plate: str, bg: BackgroundTasks):
    """Çıkış simülasyonu (paneldeki buton bu ucu çağırır). Plaka içeride olanlardan biri olmalı."""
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
    return {
        "occupancy": len(inside),
        "capacity": CAPACITY,
        "free": CAPACITY - len(inside),
        "inside": inside,
    }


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