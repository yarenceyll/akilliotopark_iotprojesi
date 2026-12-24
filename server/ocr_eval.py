"""OCR başarı oranı testi (rapordaki tablo için).

Kullanım:
    1) test_images/ klasörüne plaka fotoğrafları eklenir. Dosya adı gerçek plaka olmalıdır:
       34ABC123.jpg, 34ABC123_gece.jpg, 06XY789_2.jpg  (ilk "_" öncesi plaka sayılır)
    2) python ocr_eval.py
Çıktı: konsolda tablo + ocr_results.csv
"""
import csv
import re
import sys
from pathlib import Path

import vision
from config import BASE_DIR

PLATE_NAME = re.compile(r"\d{2}[A-Z]{1,3}\d{2,4}")   # dosya adı plaka biçimindeyse puanlanır
IMG_DIR = Path(sys.argv[1]) if len(sys.argv) > 1 else BASE_DIR / "test_images"


def main():
    files = sorted(p for p in IMG_DIR.glob("*") if p.suffix.lower() in {".jpg", ".jpeg", ".png"})
    if not files:
        print(f"{IMG_DIR} boş.")
        return
    rows, ok, scored = [], 0, 0
    for f in files:
        truth = vision.normalize(f.stem.split("_")[0])
        labeled = bool(PLATE_NAME.fullmatch(truth))      # dosya adı plaka değilse yalnızca okunan değer gösterilir
        r = vision.read_plate(f.read_bytes())
        pred = r["plate"] or ""
        if labeled:
            scored += 1
            hit = pred == truth
            ok += hit
            verdict = "DOĞRU" if hit else "YANLIŞ"
            mark = "✓" if hit else "✗"
        else:
            truth, verdict, mark = "?", "PUANSIZ", "-"
        rows.append([f.name, truth, pred, f"{r['confidence']:.2f}", r["method"], verdict])
        print(f"{f.name:28} gerçek={truth:10} okunan={pred:10} güven={r['confidence']:.2f} {mark}")
    if scored:
        print(f"\nBaşarı (sadece adı plaka olan {scored} fotoğraf): {ok}/{scored} = %{100 * ok / scored:.1f}")
    print(f"Puanlanmayan: {len(files) - scored} fotoğraf (adı plaka değil)")
    with open(BASE_DIR / "ocr_results.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["dosya", "gercek", "okunan", "guven", "yontem", "sonuc"])
        w.writerows(rows)
    print("Kaydedildi: ocr_results.csv")


if __name__ == "__main__":
    main()
