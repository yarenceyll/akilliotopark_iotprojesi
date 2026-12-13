"""Plaka tespiti (YOLOv8) + ön işleme + OCR (EasyOCR) + whitelist eşleştirme."""
import re

import cv2
import numpy as np

from config import (BASE_DIR, DETECT_CONF, FALLBACK_ROI, MAX_EDIT_DISTANCE, MODEL_PATH, OCR_MIN_CONF,
                    ROBOFLOW_API_KEY, ROBOFLOW_MODEL_ID)

_yolo = None
_ocr = None
_rf_client = None
_rf_disabled = False        # API bir kez hata verirse demo sırasında tekrar tekrar beklememek için


def _get_rf():
    global _rf_client
    if _rf_client is None and ROBOFLOW_API_KEY:
        from inference_sdk import InferenceConfiguration, InferenceHTTPClient
        _rf_client = InferenceHTTPClient(
            api_url="https://serverless.roboflow.com", api_key=ROBOFLOW_API_KEY
        ).configure(InferenceConfiguration(api_key_transport="header", confidence_threshold=DETECT_CONF))
    return _rf_client


def _rf_boxes(infer, img, dx=0, dy=0):
    """infer(img) -> Roboflow tahminleri. Plaka oranına uyanları (x1,y1,x2,y2,güven) olarak döndürür."""
    boxes = []
    for p in infer(img).get("predictions", []):
        if p["height"] <= 0 or not 1.5 <= p["width"] / p["height"] <= 8:    # plaka oranı değilse ele
            continue
        boxes.append((p["x"] - p["width"] / 2 + dx, p["y"] - p["height"] / 2 + dy,
                      p["x"] + p["width"] / 2 + dx, p["y"] + p["height"] / 2 + dy, p["confidence"]))
    return boxes


def _find_plate_box(infer, img):
    """Önce tüm görüntüde arar; bulamazsa görüntüyü üst üste binen 6 parçaya bölüp parça parça arar
    (büyük sahnede küçük kalan plakalar için; her parça ayrı API çağrısıdır)."""
    boxes = _rf_boxes(infer, img)
    if not boxes:
        h, w = img.shape[:2]
        tw, th = int(w * 0.6), int(h * 0.6)
        for y0 in (0, h - th):
            for x0 in (0, (w - tw) // 2, w - tw):
                tile = img[y0:y0 + th, x0:x0 + tw]
                boxes += _rf_boxes(infer, tile, x0, y0)
    return max(boxes, key=lambda b: b[4]) if boxes else None


def _detect_roboflow(img):
    """Roboflow bulut API'si ile plaka bölgesini bulur. Başarısızsa None."""
    global _rf_disabled
    client = _get_rf()
    if client is None or _rf_disabled:
        return None
    try:
        best = _find_plate_box(lambda im: client.infer(im, model_id=ROBOFLOW_MODEL_ID), img)
    except Exception as e:                       # internet yok, kota bitti, anahtar yanlış...
        print(f"[UYARI] Roboflow API hatası, sabit kırpmaya düşülüyor: {e}")
        _rf_disabled = True
        return None
    if best is None:
        return None
    h, w = img.shape[:2]
    x1, y1, x2, y2 = (int(v) for v in best[:4])
    pad = 4
    return img[max(0, y1 - pad):min(h, y2 + pad), max(0, x1 - pad):min(w, x2 + pad)]


def _get_yolo():
    global _yolo
    if _yolo is None and MODEL_PATH.exists():
        from ultralytics import YOLO
        _yolo = YOLO(str(MODEL_PATH))
    return _yolo


def _get_ocr():
    global _ocr
    if _ocr is None:
        import easyocr
        _ocr = easyocr.Reader(["en"], gpu=False)   # plakada sadece harf/rakam var
    return _ocr


def decode(image_bytes: bytes):
    arr = np.frombuffer(image_bytes, np.uint8)
    return cv2.imdecode(arr, cv2.IMREAD_COLOR)


def detect_plate(img):
    """Plaka bölgesini kırpıp döndürür. Model yoksa/bulamazsa sabit bölgeye düşer.
    Dönüş: (kırpılmış_görüntü, yöntem)"""
    h, w = img.shape[:2]
    model = _get_yolo()
    if model is not None:
        res = model.predict(img, conf=DETECT_CONF, verbose=False)[0]
        if len(res.boxes):
            best = max(res.boxes, key=lambda b: float(b.conf))
            x1, y1, x2, y2 = map(int, best.xyxy[0].tolist())
            pad = 4
            crop = img[max(0, y1 - pad):min(h, y2 + pad), max(0, x1 - pad):min(w, x2 + pad)]
            return crop, "yolo"
    crop = _detect_roboflow(img)
    if crop is not None and crop.size:
        return crop, "roboflow_api"
    fx1, fy1, fx2, fy2 = FALLBACK_ROI
    return img[int(h * fy1):int(h * fy2), int(w * fx1):int(w * fx2)], "fallback_roi"


def preprocess(crop):
    """Gri ton + büyütme + kontrast + eşikleme. Düşük çözünürlüklü ESP32-CAM için kritik."""
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    gray = cv2.resize(gray, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
    gray = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)
    gray = cv2.GaussianBlur(gray, (3, 3), 0)
    _, thr = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return gray, thr


def normalize(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper())


PLATE_RE = re.compile(r"\d{2}[A-Z]{1,3}\d{2,4}")
DEBUG_DIR = BASE_DIR / "debug"
MAX_CROP_WIDTH = 450

# OCR'ın sık karıştırdığı harfler (il kodu her zaman rakamdır)
_TO_DIGIT = str.maketrans("OQDIZSB", "0001258")


def fix_turkish_format(p: str) -> str:
    """Türk plakasında ilk 2 karakter il kodudur (rakam). Sadece düzeltilmiş hâli plaka
    biçimine uyuyorsa uygular (il kodu eksik okunmuşsa metni bozmaz)."""
    if len(p) < 6:
        return p
    fixed = p[:2].translate(_TO_DIGIT) + p[2:]
    return fixed if PLATE_RE.fullmatch(fixed) else p


def _candidates(results):
    """OCR parçalarından aday plaka metinleri üretir.
    Plakalar çoğu zaman '41', 'BCU', '974' gibi parçalara bölünür; parçaları soldan sağa birleştirir.
    Plaka karakterleri kırpmadaki en uzun yazıdır: bayi/ilçe yazıları gibi belirgin küçük yazılar elenir.
    Dönüş: [(metin, güven)]"""
    items = []
    for box, text, conf in results:
        t = normalize(text)
        if t:
            ys = [p[1] for p in box]
            items.append((min(p[0] for p in box), max(ys) - min(ys), t, float(conf)))
    if not items:
        return []
    tallest = max(i[1] for i in items)
    items = [i for i in items if i[1] >= 0.6 * tallest]     # küçük yazıları ele
    items.sort(key=lambda i: i[0])
    parts = [(t, c) for _, _, t, c in items]
    cands = [(t, c) for t, c in parts if len(t) >= 4]
    if len(parts) > 1:
        joined = "".join(t for t, _ in parts)
        if joined.startswith("TR") and len(joined) >= 8:      # plakadaki TR şeridi
            joined = joined[2:]
        cands.append((joined, sum(c for _, c in parts) / len(parts)))
    return cands


def _blue_strip_edge(crop) -> int:
    """Plakanın solundaki mavi TR şeridinin sağ kenarını (px) bulur; yoksa 0."""
    h, w = crop.shape[:2]
    blue = cv2.inRange(cv2.cvtColor(crop, cv2.COLOR_BGR2HSV), (95, 50, 30), (135, 255, 255))
    dense = np.where(blue.sum(axis=0) / 255 > h * 0.3)[0]
    dense = dense[dense < w * 0.3]
    return int(dense.max()) + 1 if len(dense) else 0


def _pad(img, n=30):
    return cv2.copyMakeBorder(img, n, n, n, n, cv2.BORDER_CONSTANT, value=255)


def _extra_variants(crop):
    """Küçük/çerçeveli plakalar için: mavi şeridi atıp büyütülmüş, kenar boşluklu gri görüntüler."""
    edge = _blue_strip_edge(crop)
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    out = []
    for x0, scale in ((edge + 1, 6), (edge + 1, 8), (edge + 4, 4), (edge + 4, 6)):
        sub = gray[int(h * 0.1):int(h * 0.9), x0:int(w * 0.97)]
        if sub.shape[1] >= 10:
            out.append(_pad(cv2.resize(sub, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)))
    return out


def read_plate(image_bytes: bytes) -> dict:
    """Görüntüden plaka metni okur.
    Dönüş: {plate, raw, confidence, method, crop}; okunamadıysa plate=None (raw: ham OCR çıktısı)"""
    img = decode(image_bytes)
    if img is None:
        return {"plate": None, "raw": "", "confidence": 0.0, "method": "decode_error", "crop": None}
    crop, method = detect_plate(img)
    if crop.shape[1] > MAX_CROP_WIDTH:                # çok büyük kırpmalar yavaş ve gereksiz
        f = MAX_CROP_WIDTH / crop.shape[1]
        crop = cv2.resize(crop, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    gray, thr = preprocess(crop)

    try:                                              # hata ayıklama: son kırpmayı kaydet
        DEBUG_DIR.mkdir(exist_ok=True)
        cv2.imwrite(str(DEBUG_DIR / "last_crop.jpg"), crop)
        cv2.imwrite(str(DEBUG_DIR / "last_gray.jpg"), gray)
        cv2.imwrite(str(DEBUG_DIR / "last_thr.jpg"), thr)
    except Exception:
        pass

    def ocr(variant):
        return _candidates(_get_ocr().readtext(
            variant, allowlist="ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"))

    def good(cs):                                     # biçime uyan ve güvenilir aday var mı
        return any(PLATE_RE.fullmatch(fix_turkish_format(t)) and c >= 0.6 for t, c in cs)

    cands = []
    for variant in (gray, thr):                       # önce standart ön işleme
        cands += ocr(variant)
    if not good(cands):                               # olmadıysa mavi şeritsiz büyütülmüş varyantlar
        for variant in _extra_variants(crop):
            cands += ocr(variant)
            if good(cands):
                break

    fitting = [c for c in cands if PLATE_RE.fullmatch(fix_turkish_format(c[0]))]
    pool = fitting or [c for c in cands if len(c[0]) >= 4]
    if not pool:
        return {"plate": None, "raw": "", "confidence": 0.0, "method": method, "crop": crop}
    text, conf = max(pool, key=lambda c: c[1])
    if conf < OCR_MIN_CONF:
        return {"plate": None, "raw": text, "confidence": conf, "method": method, "crop": crop}
    return {"plate": fix_turkish_format(text), "raw": text, "confidence": conf,
            "method": method, "crop": crop}


# ---------- whitelist eşleştirme ----------
def edit_distance(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def match_whitelist(plate: str, whitelist: list[str]):
    """Tam eşleşme varsa onu, yoksa en fazla MAX_EDIT_DISTANCE uzaklıktaki TEK adayı döndürür.
    Birden fazla aday eşit yakınsa güvenlik için reddeder (None)."""
    if not plate:
        return None
    if plate in whitelist:
        return plate
    scored = sorted((edit_distance(plate, w), w) for w in whitelist)
    if scored and scored[0][0] <= MAX_EDIT_DISTANCE:
        if len(scored) == 1 or scored[1][0] > scored[0][0]:
            return scored[0][1]
    return None
