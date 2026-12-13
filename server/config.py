"""Merkezi ayarlar. Değerleri ortam değişkeniyle de değiştirebilirsin."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

# --- Otopark ---
CAPACITY = int(os.getenv("CAPACITY", "10"))          # maketteki park yeri sayısı

# --- Donanım (Kişi A) ---
# True: ESP32 yokken sahte kamera/bariyer kullanılır. A'nın fonksiyonları hazır olunca False yap.
MOCK_HARDWARE = os.getenv("MOCK_HARDWARE", "1") == "1"
ESP32_URL = os.getenv("ESP32_URL", "http://192.168.1.50")   # ESP32-CAM IP adresi
MOCK_IMAGE_DIR = BASE_DIR / "mock_images"                    # sahte kamera bu klasörden okur
HTTP_TIMEOUT = 5                                             # saniye

# --- Görüntü işleme ---
MODEL_PATH = Path(os.getenv("PLATE_MODEL", BASE_DIR / "models" / "plate.pt"))
DETECT_CONF = float(os.getenv("DETECT_CONF", "0.25"))
# Roboflow bulut API (yerel plate.pt yokken kullanılır). Anahtarı KODA YAZMA, ortam değişkeni ver:
#   export ROBOFLOW_API_KEY=xxxx        (Windows PowerShell: $env:ROBOFLOW_API_KEY="xxxx")
ROBOFLOW_API_KEY = os.getenv("ROBOFLOW_API_KEY", "")
ROBOFLOW_MODEL_ID = os.getenv("ROBOFLOW_MODEL_ID", "license-plate-detection-agqth/3")
OCR_MIN_CONF = float(os.getenv("OCR_MIN_CONF", "0.40"))
# Model bulunamazsa kullanılacak sabit kırpma bölgesi (görüntünün oranı: x1, y1, x2, y2)
FALLBACK_ROI = (0.20, 0.35, 0.80, 0.75)
MAX_EDIT_DISTANCE = int(os.getenv("MAX_EDIT_DISTANCE", "2"))  # OCR en fazla 2 karakter şaşırırsa tolerans (tek aday şartıyla)

# --- Veritabanı (Kişi C bu dosyayı okuyacak) ---
DB_PATH = Path(os.getenv("DB_PATH", BASE_DIR / "parking.db"))

# Aynı plaka bu süre (sn) içinde tekrar okunursa yeni olay sayılmaz (çift okuma engeli)
COOLDOWN_SEC = 8
