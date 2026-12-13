"""Donanım arayüzü. Kişi A gerçek fonksiyonları yazana kadar MOCK_HARDWARE=1 ile sahte çalışır.

Sözleşme (A ile ortak karar, değişmemeli):
    capture_image() -> bytes   JPEG baytları; hata olursa None
    open_barrier()  -> bool    komut başarılıysa True
    close_barrier() -> bool
    deny()          -> bool    kırmızı LED + buzzer (bariyer kapalı kalır)
Gerçek ESP32 endpoint'leri: GET /capture, GET /open, GET /close, GET /deny
"""
import itertools

import requests

from config import ESP32_URL, HTTP_TIMEOUT, MOCK_HARDWARE, MOCK_IMAGE_DIR

_mock_cycle = None


def _mock_files():
    return sorted(p for p in MOCK_IMAGE_DIR.glob("*") if p.suffix.lower() in {".jpg", ".jpeg", ".png"})


def capture_image():
    if MOCK_HARDWARE:
        global _mock_cycle
        if _mock_cycle is None:
            files = _mock_files()
            if not files:
                print("[MOCK] mock_images/ boş, fotoğraf ekle.")
                return None
            _mock_cycle = itertools.cycle(files)
        path = next(_mock_cycle)
        print(f"[MOCK] kamera: {path.name}")
        return path.read_bytes()
    try:
        r = requests.get(f"{ESP32_URL}/capture", timeout=HTTP_TIMEOUT)
        r.raise_for_status()
        return r.content
    except requests.RequestException as e:
        print(f"[HATA] capture_image: {e}")
        return None


def _command(path: str) -> bool:
    try:
        return requests.get(f"{ESP32_URL}{path}", timeout=HTTP_TIMEOUT).ok
    except requests.RequestException as e:
        print(f"[HATA] {path}: {e}")
        return False


def open_barrier() -> bool:
    if MOCK_HARDWARE:
        print("[MOCK] BARİYER AÇ")
        return True
    return _command("/open")


def close_barrier() -> bool:
    if MOCK_HARDWARE:
        print("[MOCK] BARİYER KAPAT")
        return True
    return _command("/close")


def deny() -> bool:
    """Reddedilen araç için kırmızı LED + buzzer. Başarısız olursa akışı bozmaz."""
    if MOCK_HARDWARE:
        print("[MOCK] KIRMIZI LED + BUZZER")
        return True
    return _command("/deny")
