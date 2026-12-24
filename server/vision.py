"""Plaka tespiti (YOLOv8 / Roboflow / kenar yoğunluklu beyaz plaka bulucu) + hızlı OCR."""
import re

import cv2
import numpy as np

from config import (BASE_DIR, DETECT_CONF, FALLBACK_ROI, MAX_EDIT_DISTANCE, MODEL_PATH, OCR_MIN_CONF,
                    ROBOFLOW_API_KEY, ROBOFLOW_MODEL_ID)

_yolo = None
_ocr = None
_rf_client = None
_rf_disabled = False

SAVE_DEBUG = False  # debug klasörüne ara görüntüleri kaydet
MAX_CROP_WIDTH = 320  # OCR öncesi kırpma genişliği (px)


def _get_rf():
    global _rf_client
    if _rf_client is None and ROBOFLOW_API_KEY:
        from inference_sdk import InferenceConfiguration, InferenceHTTPClient
        _rf_client = InferenceHTTPClient(
            api_url="https://serverless.roboflow.com", api_key=ROBOFLOW_API_KEY
        ).configure(InferenceConfiguration(api_key_transport="header", confidence_threshold=DETECT_CONF))
    return _rf_client


def _detect_roboflow(img):
    """Roboflow ile tek istekte plaka arar; 401/hata durumunda hemen devre dışı bırakır."""
    global _rf_disabled
    client = _get_rf()
    if client is None or _rf_disabled:
        return None
    try:
        preds = client.infer(img, model_id=ROBOFLOW_MODEL_ID).get("predictions", [])
    except Exception as e:
        print(f"[UYARI] Roboflow API hatası (devre dışı bırakıldı, yerel tespit aktif): {e}")
        _rf_disabled = True
        return None

    boxes = []
    for p in preds:
        if p["height"] <= 0 or not 1.5 <= p["width"] / p["height"] <= 8:
            continue
        boxes.append((
            p["x"] - p["width"] / 2,
            p["y"] - p["height"] / 2,
            p["x"] + p["width"] / 2,
            p["y"] + p["height"] / 2,
            p["confidence"],
        ))
    if not boxes:
        return None

    best = max(boxes, key=lambda b: b[4])
    h, w = img.shape[:2]
    x1, y1, x2, y2 = (int(v) for v in best[:4])
    pad = 6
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
        _ocr = easyocr.Reader(["en"], gpu=False)
    return _ocr


def decode(image_bytes: bytes):
    arr = np.frombuffer(image_bytes, np.uint8)
    return cv2.imdecode(arr, cv2.IMREAD_COLOR)


def enhance_lighting(img):
    """Karanlık ESP32-CAM karesini tespit ve OCR öncesinde aydınlatır."""
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
    l_ch, a_ch, b_ch = cv2.split(lab)
    mean_l = float(l_ch.mean())
    if mean_l < 125:
        gamma = 0.65 if mean_l < 90 else 0.78
        lut = np.array([min(255, int(((i / 255.0) ** gamma) * 255)) for i in range(256)], dtype=np.uint8)
        l_ch = cv2.LUT(l_ch, lut)
    l_ch = cv2.createCLAHE(clipLimit=2.2, tileGridSize=(8, 8)).apply(l_ch)
    return cv2.cvtColor(cv2.merge((l_ch, a_ch, b_ch)), cv2.COLOR_LAB2BGR)


def _find_bright_plate_crop(img):
    """Tam karede üzerinde harf kenarları bulunan parlak dikdörtgen plakayı bulur (~3 ms)."""
    h, w = img.shape[:2]
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    thresh_val = max(120, int(np.percentile(blur, 75)))
    _, mask = cv2.threshold(blur, thresh_val, 255, cv2.THRESH_BINARY)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (9, 3))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)

    # Boş beyaz kâğıt/parlamaları elemek için dikey harf kenar yoğunluğunu hesapla
    sobel_x = cv2.convertScaleAbs(cv2.Sobel(gray, cv2.CV_16S, 1, 0, ksize=3))

    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    best = None
    for cnt in contours:
        x, y, cw, ch = cv2.boundingRect(cnt)
        if ch < 12 or cw < 40:
            continue
        aspect = cw / float(ch)
        if not (1.7 <= aspect <= 7.5):
            continue
        area = cw * ch
        if area < 550 or area > (w * h * 0.55):
            continue
        fill_ratio = cv2.contourArea(cnt) / float(area)
        if fill_ratio < 0.45:
            continue

        iy1, iy2 = y + int(ch * 0.15), y + int(ch * 0.85)
        ix1, ix2 = x + int(cw * 0.08), x + int(cw * 0.92)
        inner = sobel_x[iy1:iy2, ix1:ix2]
        edge_score = float(inner.mean()) if inner.size else 0.0
        if edge_score < 10.0:
            continue

        score = edge_score * (area ** 0.5) * fill_ratio / (1.0 + abs(aspect - 4.0) * 0.25)
        if best is None or score > best[0]:
            best = (score, x, y, cw, ch)

    if best is None:
        return None

    _, x, y, cw, ch = best
    pad_x = max(6, int(cw * 0.10))
    pad_y = max(6, int(ch * 0.25))
    crop = img[max(0, y - pad_y):min(h, y + ch + pad_y),
               max(0, x - pad_x):min(w, x + cw + pad_x)]
    return crop if crop.size else None


def detect_plate(img):
    """Sırasıyla YOLO, Roboflow, beyaz plaka konturu ve sabit kırpma bölgesini dener."""
    h, w = img.shape[:2]
    model = _get_yolo()
    if model is not None:
        res = model.predict(img, conf=DETECT_CONF, verbose=False)[0]
        if len(res.boxes):
            best = max(res.boxes, key=lambda b: float(b.conf))
            x1, y1, x2, y2 = map(int, best.xyxy[0].tolist())
            pad = 6
            crop = img[max(0, y1 - pad):min(h, y2 + pad), max(0, x1 - pad):min(w, x2 + pad)]
            return crop, "yolo"

    crop = _detect_roboflow(img)
    if crop is not None and crop.size:
        return crop, "roboflow_api"

    crop = _find_bright_plate_crop(img)
    if crop is not None and crop.size:
        return crop, "contour_plate"

    fx1, fy1, fx2, fy2 = FALLBACK_ROI
    return img[int(h * fy1):int(h * fy2), int(w * fx1):int(w * fx2)], "fallback_roi"

def warmup():
    """OCR ve YOLO modelini önceden yükler."""
    _get_yolo()
    _get_ocr()

def remove_blue_strip(crop):
    """Plakanın solundaki mavi TR şeridini beyaza boyar; aksi halde OCR bu şeridi 'J' veya 'I' olarak okuyabilir."""
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, (90, 60, 30), (135, 255, 255))
    if cv2.countNonZero(mask) == 0:
        return crop
    mask = cv2.dilate(mask, np.ones((5, 5), np.uint8))
    out = crop.copy()
    out[mask > 0] = (255, 255, 255)
    return out


def preprocess(crop, tight_crop=True):
    """Kırpmayı griye çevirip ölçekler; gri görüntüyü ve Otsu eşiklenmiş halini döndürür."""
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    _, cw = gray.shape[:2]

    if tight_crop:
        scale = min(3.0, max(1.5, 320.0 / max(1, cw)))
    else:
        scale = min(1.3, max(1.0, 480.0 / max(1, cw)))

    if scale != 1.0:
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)

    blur = cv2.GaussianBlur(gray, (3, 3), 0)
    _, thr = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return gray, thr

def normalize(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper())


# Plaka düzeni (sabit): [2 rakam] + [1-3 harf] + [2-3 rakam]   ör. 34ABC123, 06XY78, 63VT079
PLATE_RE = re.compile(r"\d{2}[A-Z]{1,3}\d{2,3}")
DEBUG_DIR = BASE_DIR / "debug"
MAX_CROP_WIDTH = 440

# OCR'ın sık karıştırdığı karakterler: rakam olması gereken yerde harf, harf olması gereken yerde rakam
_TO_DIGIT = str.maketrans("OQDIZSBG", "00012586")
_TO_LETTER = str.maketrans("0125864", "OIZSBGA")


def fix_turkish_format(p: str) -> str:
    """Okunan metni sabit plaka düzenine oturtur; oturmazsa olduğu gibi döndürür.

    Her olası (harf sayısı 1-3, son rakam sayısı 2-3) bölünmesi için ilk 2 karakteri rakama,
    ortayı harfe, sonu rakama çevirir; en az karakter değiştiren adayı seçer (en fazla 2 değişiklik).
    """
    p = normalize(p)
    if p.startswith("TR") and len(p) >= 7:
        p = p[2:]
    if PLATE_RE.fullmatch(p):
        return p
    # Plaka her zaman rakamla başlar: baştaki harf mavi şerit/kenar gürültüsüdür (ör. 'J35DEF210')
    while len(p) > 6 and p[0] in "JIL" and p[1].isdigit():
        p = p[1:]
        if PLATE_RE.fullmatch(p):
            return p
    if not (5 <= len(p) <= 8):
        return p

    best, best_diff = None, 3
    for mid_len in (1, 2, 3):
        end_len = len(p) - 2 - mid_len
        if not (2 <= end_len <= 3):
            continue
        cand = (
            p[:2].translate(_TO_DIGIT)
            + p[2:2 + mid_len].translate(_TO_LETTER)
            + p[2 + mid_len:].translate(_TO_DIGIT)
        )
        if PLATE_RE.fullmatch(cand):
            diff = sum(a != b for a, b in zip(p, cand))
            if diff < best_diff:
                best, best_diff = cand, diff
    return best or p


def is_valid_plate(p: str) -> bool:
    return bool(p) and PLATE_RE.fullmatch(p) is not None


def _candidates(results):
    """Aynı yatay satırdaki OCR parçalarını birleştirir."""
    items = []
    for box, text, conf in results:
        t = normalize(text)
        if not t:
            continue
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        h = max(1.0, max(ys) - min(ys))
        yc = (min(ys) + max(ys)) / 2.0
        items.append((min(xs), yc, h, t, float(conf)))

    if not items:
        return []

    lines = []
    for it in sorted(items, key=lambda x: x[1]):
        placed = False
        for line in lines:
            ref_yc = sum(x[1] for x in line) / len(line)
            ref_h = max(x[2] for x in line)
            if abs(it[1] - ref_yc) <= 0.75 * max(ref_h, it[2]):
                line.append(it)
                placed = True
                break
        if not placed:
            lines.append([it])

    cands = []
    for line in lines:
        line.sort(key=lambda x: x[0])
        tallest = max(x[2] for x in line)
        filtered = [x for x in line if x[2] >= 0.55 * tallest]
        parts = [(x[3], x[4]) for x in filtered]

        for t, c in parts:
            if len(t) >= 5:
                cands.append((t, c))

        if len(parts) > 1:
            joined = "".join(t for t, _ in parts)
            if joined.startswith("TR") and len(joined) >= 7:
                joined = joined[2:]
            if 5 <= len(joined) <= 9:
                avg_c = sum(c for _, c in parts) / len(parts)
                cands.append((joined, avg_c))
    return cands


def read_plate(image_bytes: bytes) -> dict:
    """En fazla 2 OCR çağrısı ile hızlı ve güvenilir plaka okuma."""
    img = decode(image_bytes)
    if img is None:
        return {"plate": None, "raw": "", "confidence": 0.0, "method": "decode_error", "crop": None}

    work = enhance_lighting(img)
    crop, method = detect_plate(work)
    tight_crop = method in ("yolo", "roboflow_api", "contour_plate")
    crop = remove_blue_strip(crop)
    gray, thr = preprocess(crop, tight_crop=tight_crop)

    if SAVE_DEBUG:
        try:
            DEBUG_DIR.mkdir(exist_ok=True)
            cv2.imwrite(str(DEBUG_DIR / "last_enhanced.jpg"), work)
            cv2.imwrite(str(DEBUG_DIR / "last_crop.jpg"), crop)
            cv2.imwrite(str(DEBUG_DIR / "last_gray.jpg"), gray)
        except Exception:
            pass

    def ocr(variant):
        return _candidates(_get_ocr().readtext(
            variant,
            allowlist="ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789",
            decoder="greedy",
            mag_ratio=1.0,
            canvas_size=640,
            width_ths=0.9,
        ))

    def good(cs):
        return any(PLATE_RE.fullmatch(fix_turkish_format(t)) and c >= 0.45 for t, c in cs)

    # 1. OCR: ana kırpma
    cands = ocr(gray)

    # 2. OCR (gerekirse en fazla 1 ek deneme)
    if not good(cands):
        if method in ("yolo", "roboflow_api"):
            cands += ocr(thr)
        elif method == "contour_plate":
            # Kontur plaka dışında parlak bir nesneyi bulmuş olabilir: tüm kare bir kez daha okunur
            full_gray, _ = preprocess(work, tight_crop=False)
            full_cands = ocr(full_gray)
            if full_cands:
                cands += full_cands
                if good(full_cands):
                    method = "full_frame"

    # Sadece sabit plaka düzenine (2 rakam + 1-3 harf + 2-3 rakam) oturan okumalar kabul edilir
    pool = [c for c in cands if is_valid_plate(fix_turkish_format(c[0]))]

    if not pool:
        raw_best = max(cands, key=lambda c: c[1]) if cands else ("", 0.0)
        return {"plate": None, "raw": raw_best[0], "confidence": raw_best[1], "method": method, "crop": crop}

    text, conf = max(pool, key=lambda c: c[1])
    if conf < OCR_MIN_CONF:
        return {"plate": None, "raw": text, "confidence": conf, "method": method, "crop": crop}

    return {
        "plate": fix_turkish_format(text),
        "raw": text,
        "confidence": conf,
        "method": method,
        "crop": crop,
    }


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
    """Tam eşleşme varsa onu, yoksa en fazla MAX_EDIT_DISTANCE uzaklıktaki TEK adayı döndürür."""
    if not plate:
        return None
    if plate in whitelist:
        return plate
    scored = sorted((edit_distance(plate, w), w) for w in whitelist)
    if scored and scored[0][0] <= MAX_EDIT_DISTANCE:
        if len(scored) == 1 or scored[1][0] > scored[0][0]:
            return scored[0][1]
    return None