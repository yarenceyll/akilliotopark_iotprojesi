"""Otomatik giriş tetikleyici (PC tarafı).

ESP32-CAM'den periyodik olarak kare alır. Kapıya gelen araç sabitlendiğinde sunucunun
POST /entry ucunu çağırır; girişin elle tetiklenmesi gerekmez.

Not: main.py içinde yerleşik otomatik tarama vardır. İkisi aynı anda çalıştırılmamalıdır.

Çalıştırma (server klasöründe, sunucu ayrı bir pencerede çalışırken):
    python auto_entry.py
    python auto_entry.py --debug        # eşik ayarı için fark değerlerini yazdırır

Ortam değişkenleri: ESP32_URL (varsayılan http://172.20.10.3), SERVER_URL (http://localhost:8000)
"""
import argparse
import os
import time

import cv2
import numpy as np
import requests

ESP32_URL = os.getenv("ESP32_URL", "http://172.20.10.3")
SERVER_URL = os.getenv("SERVER_URL", "http://localhost:8000")

POLL_SEC = 0.6            # iki kontrol arası
PRESENT_THRESHOLD = 14.0  # arka plandan ortalama fark (0-255) bunu aşarsa kapıda araç var sayılır
CLEAR_THRESHOLD = 7.0     # fark bunun altına inerse kapı boş sayılır
STILL_THRESHOLD = 4.0     # iki kare arası fark bunun altındaysa görüntü sabit
STILL_FRAMES = 3          # giriş denemesi için gereken ardışık sabit kare sayısı
CLEAR_FRAMES = 4          # kapının boş sayılması için gereken ardışık boş kare sayısı
MAX_RETRY = 2             # plaka okunamazsa yapılacak en fazla ek deneme
RETRY_WAIT_SEC = 4.0


def get_frame():
    """ESP32'den bir kare alır, küçük ve bulanık gri görüntü döndürür. Hata olursa None."""
    try:
        r = requests.get(f"{ESP32_URL}/capture", timeout=5)
        r.raise_for_status()
        img = cv2.imdecode(np.frombuffer(r.content, np.uint8), cv2.IMREAD_GRAYSCALE)
        if img is None:
            return None
        return cv2.GaussianBlur(cv2.resize(img, (160, 120)), (5, 5), 0).astype(np.float32)
    except requests.RequestException as e:
        print(f"[HATA] kamera: {e}")
        return None


def trigger_entry():
    """Sunucuda giriş kararını tetikler. Yanıtı (dict) döndürür, hata olursa None."""
    try:
        r = requests.post(f"{SERVER_URL}/entry", timeout=180)   # ilk çağrıda OCR modeli yüklendiği için süre uzun tutuldu
        return r.json()
    except (requests.RequestException, ValueError) as e:
        print(f"[HATA] /entry: {e}")
        return None


def diff(a, b):
    return float(np.mean(np.abs(a - b)))


def run(debug=False, get=get_frame, enter=trigger_entry, sleep=time.sleep, max_loops=None):
    print(f"[BASLA] kamera={ESP32_URL} sunucu={SERVER_URL}")
    print("Kapıyı BOŞ bırak, arka plan alınıyor...")
    background = None
    while background is None:
        background = get()
        if background is None:
            sleep(1)
    print("[HAZIR] Arka plan alındı. Plakayı/aracı kameraya getir.")

    state = "IDLE"          # IDLE -> SETTLING -> (giriş denenir) -> WAIT_CLEAR -> IDLE
    prev = background
    still = clear = tries = 0
    loops = 0
    while max_loops is None or loops < max_loops:
        loops += 1
        sleep(POLL_SEC)
        frame = get()
        if frame is None:
            continue
        d_bg, d_prev = diff(frame, background), diff(frame, prev)
        prev = frame
        if debug:
            print(f"[{state:10}] arka plandan fark={d_bg:5.1f}  önceki kareden={d_prev:5.1f}")

        if state == "IDLE":
            if d_bg > PRESENT_THRESHOLD:
                state, still = "SETTLING", 0
                print("[ALGI] Bir şey göründü, sabitlenmesi bekleniyor...")
            else:   # yavaş ışık değişimlerine uyum için arka planı güncelle
                background = 0.95 * background + 0.05 * frame

        elif state == "SETTLING":
            if d_bg <= CLEAR_THRESHOLD:
                state = "IDLE"
            elif d_prev < STILL_THRESHOLD:
                still += 1
                if still >= STILL_FRAMES:
                    tries = 0
                    while True:
                        print("[GIRIS] /entry çağrılıyor...")
                        res = enter()
                        print(f"[SONUC] {res}")
                        if res and res.get("result") == "unreadable" and tries < MAX_RETRY:
                            tries += 1
                            print(f"[TEKRAR] Okunamadı, {RETRY_WAIT_SEC:.0f} sn sonra tekrar ({tries}/{MAX_RETRY})")
                            sleep(RETRY_WAIT_SEC)
                            continue
                        break
                    state, clear = "WAIT_CLEAR", 0
                    print("[BEKLE] Aracın kapıdan çekilmesi bekleniyor...")
            else:
                still = 0

        elif state == "WAIT_CLEAR":
            clear = clear + 1 if d_bg <= CLEAR_THRESHOLD else 0
            if clear >= CLEAR_FRAMES:
                state = "IDLE"
                print("[HAZIR] Kapı boş, yeni araç bekleniyor.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--debug", action="store_true", help="fark değerlerini yazdır (eşik ayarı için)")
    args = ap.parse_args()
    try:
        run(debug=args.debug)
    except KeyboardInterrupt:
        print("\nDurduruldu.")
