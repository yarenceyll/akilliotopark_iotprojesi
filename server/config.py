"""Merkezi ayarlar. Değerler ortam değişkenleriyle değiştirilebilir."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

# --- Otopark ---
CAPACITY = int(os.getenv("CAPACITY", "4"))          # maketteki park yeri sayısı

# --- Donanım ---
# MOCK_HARDWARE=1: ESP32 olmadan sahte kamera ve bariyer kullanılır. Gerçek donanım için 0 verilir.
MOCK_HARDWARE = os.getenv("MOCK_HARDWARE", "1") == "1"
ESP32_URL = os.getenv("ESP32_URL", "http://192.168.1.50")   # ESP32-CAM IP adresi
MOCK_IMAGE_DIR = BASE_DIR / "mock_images"                    # sahte kamera bu klasörden okur
HTTP_TIMEOUT = 5                                             # saniye

# --- Görüntü işleme ---
MODEL_PATH = Path(os.getenv("PLATE_MODEL", BASE_DIR / "models" / "plate.pt"))
DETECT_CONF = float(os.getenv("DETECT_CONF", "0.25"))
# Roboflow bulut API'si (yerel plate.pt yokken kullanılır). Anahtar koda yazılmaz, ortam değişkeniyle verilir:
#   export ROBOFLOW_API_KEY=xxxx        (Windows PowerShell: $env:ROBOFLOW_API_KEY="xxxx")
ROBOFLOW_API_KEY = os.getenv("ROBOFLOW_API_KEY", "")
ROBOFLOW_MODEL_ID = os.getenv("ROBOFLOW_MODEL_ID", "license-plate-detection-agqth/3")
OCR_MIN_CONF = float(os.getenv("OCR_MIN_CONF", "0.25"))
# Model bulunamazsa kullanılacak sabit kırpma bölgesi (görüntünün oranı: x1, y1, x2, y2)
FALLBACK_ROI = (0.20, 0.35, 0.80, 0.75)
MAX_EDIT_DISTANCE = int(os.getenv("MAX_EDIT_DISTANCE", "2"))  # whitelist eşleşmesinde izin verilen en fazla karakter hatası (tek aday şartıyla)

# --- Veritabanı (analytics paneli bu dosyayı salt okunur açar) ---
DB_PATH = Path(os.getenv("DB_PATH", BASE_DIR / "parking.db"))

# Aynı plaka bu süre (sn) içinde tekrar okunursa yeni olay sayılmaz (çift okuma engeli)
COOLDOWN_SEC = 8
