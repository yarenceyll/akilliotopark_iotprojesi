"""Sahte ESP32-CAM: sunucuyu gerçek donanım olmadan test etmek için HTTP uç noktalarını taklit eder.

Çalıştırma: python fake_esp32.py
Adresler:   /capture /open /close /deny /status   (port 9000)

/capture yanıtının kaynağı:
  1) PHONE_SHOT_URL ayarlıysa telefondan canlı kare alınır (örnek: Android "IP Webcam"
     uygulaması -> http://192.168.1.50:8080/shot.jpg)
  2) Aksi halde FOTO_KLASORU içindeki fotoğraflar sırayla döndürülür (sona gelince başa döner)
  3) Sıradaki fotoğrafı elle seçmek için: http://localhost:9000/sec?dosya=34ABC123_3cm.jpg
"""
import json
import os
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

import requests

PORT = int(os.getenv("FAKE_ESP_PORT", "9000"))
FOTO_KLASORU = os.getenv("FOTO_KLASORU", "gercek_test")
PHONE_SHOT_URL = os.getenv("PHONE_SHOT_URL", "")
UZANTILAR = (".jpg", ".jpeg", ".png")

durum = {"barrier": "closed", "sira": 0, "secili": None, "baslangic": time.time()}


def klasor_fotolari():
    if not os.path.isdir(FOTO_KLASORU):
        return []
    return sorted(f for f in os.listdir(FOTO_KLASORU) if f.lower().endswith(UZANTILAR))


def siradaki_foto():
    """(bytes, dosya_adi) döndürür, fotoğraf yoksa (None, None)."""
    if durum["secili"]:
        ad = durum["secili"]
        durum["secili"] = None
    else:
        liste = klasor_fotolari()
        if not liste:
            return None, None
        ad = liste[durum["sira"] % len(liste)]
        durum["sira"] += 1
    with open(os.path.join(FOTO_KLASORU, ad), "rb") as f:
        return f.read(), ad


class Handler(BaseHTTPRequestHandler):
    def _json(self, kod, veri):
        govde = json.dumps(veri).encode()
        self.send_response(kod)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(govde)))
        self.end_headers()
        self.wfile.write(govde)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/capture":
            if PHONE_SHOT_URL:
                try:
                    img = requests.get(PHONE_SHOT_URL, timeout=3).content
                    ad = "telefon"
                except Exception as e:
                    print(f"[ESP] telefon kamerasina ulasilamadi: {e}")
                    return self._json(503, {"ok": False, "error": "camera"})
            else:
                img, ad = siradaki_foto()
                if img is None:
                    print(f"[ESP] '{FOTO_KLASORU}' klasorunde foto yok")
                    return self._json(503, {"ok": False, "error": "no image"})
            print(f"[ESP] /capture -> {ad}")
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(img)))
            self.end_headers()
            self.wfile.write(img)
        elif u.path == "/open":
            durum["barrier"] = "open"
            print("[ESP] SERVO ACIK + YESIL LED")
            self._json(200, {"ok": True})
        elif u.path == "/close":
            durum["barrier"] = "closed"
            print("[ESP] SERVO KAPALI")
            self._json(200, {"ok": True})
        elif u.path == "/deny":
            print("[ESP] KIRMIZI LED + BUZZER")
            self._json(200, {"ok": True})
        elif u.path == "/status":
            self._json(200, {"barrier": durum["barrier"], "rssi": -55,
                             "uptime": int(time.time() - durum["baslangic"])})
        elif u.path == "/sec":
            ad = parse_qs(u.query).get("dosya", [""])[0]
            if ad and os.path.isfile(os.path.join(FOTO_KLASORU, os.path.basename(ad))):
                durum["secili"] = os.path.basename(ad)
                print(f"[ESP] sonraki /capture: {durum['secili']}")
                self._json(200, {"ok": True, "sonraki": durum["secili"]})
            else:
                self._json(404, {"ok": False, "error": "dosya yok"})
        else:
            self._json(404, {"ok": False})

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    kaynak = PHONE_SHOT_URL or f"klasor: {FOTO_KLASORU} ({len(klasor_fotolari())} foto)"
    print(f"Sahte ESP32 http://127.0.0.1:{PORT} adresinde. Kaynak -> {kaynak}")
    HTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
