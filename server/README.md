# server/: plaka okuma ve giriş kararı (Kişi B)

FastAPI ile yazılmış arka uç. Kameradan gelen görüntüyü alır, plakayı bulur ve okur, kayıtlı plakalar listesine bakar, bariyere komut verir ve her olayı SQLite'a yazar.

```
görüntü -> plaka tespiti -> OCR -> whitelist -> bariyer komutu -> log
```

```mermaid
sequenceDiagram
    participant ESP as ESP32-CAM
    participant API as FastAPI (main.py)
    participant V as vision.py
    participant DB as SQLite (db.py)

    API->>ESP: GET /capture
    ESP-->>API: JPEG
    API->>V: read_plate(görüntü)
    V-->>API: plaka, güven, yöntem
    API->>DB: kayıtlı plakalar, içerideki araçlar
    DB-->>API: whitelist, doluluk
    alt kayıtlı ve otopark dolu değil
        API->>ESP: GET /open
        API->>DB: log_event(entry)
        Note over API,ESP: 4 sn sonra GET /close
    else kayıtsız, okunamadı, dolu ya da zaten içeride
        API->>ESP: GET /deny
        API->>DB: log_event(denied, unreadable veya full)
    end
```

## Dosyalar

| Dosya | Görevi |
|---|---|
| `main.py` | FastAPI uç noktaları ve giriş/çıkış karar akışı |
| `vision.py` | Plaka tespiti, ön işleme, EasyOCR, plaka biçimi düzeltme, bulanık eşleştirme |
| `db.py` | SQLite şeması (`plates`, `entry_log`) ve yardımcı fonksiyonlar |
| `hardware.py` | ESP32 arayüzü (`capture_image`, `open_barrier`, `close_barrier`, `deny`), mock modu |
| `config.py` | Ayarlar (ortam değişkeniyle değiştirilebilir) |
| `ocr_eval.py` | Klasördeki fotoğraflarla OCR başarı testi, `ocr_results.csv` üretir |
| `fake_esp32.py` | Gerçek donanım olmadan test için sahte ESP32 |
| `auto_entry.py` | `main.py` içindeki yerleşik otomatik taramaya alternatif, ayrı çalışan giriş tetikleyici. İkisi aynı anda çalıştırılmaz |
| `test_images/` | Maket plakalarının sentetik test fotoğrafları |

## Kurulum

Python 3.10 veya üstü önerilir.

```
cd server
python -m venv .venv
.venv\Scripts\activate          # Linux/Mac: source .venv/bin/activate
pip install -r requirements.txt
```

İlk çalıştırmada EasyOCR kendi modellerini indirir, bu yüzden internet gerekir.

## Çalıştırma

```
uvicorn main:app --host 0.0.0.0 --port 8000
```

Swagger arayüzü: http://localhost:8000/docs

Plaka tespiti için dört yol denenir, sırayla: yerel `models/plate.pt` (varsa), Roboflow bulut API'si (anahtar varsa), parlak plaka konturu (OpenCV), sabit kırpma bölgesi. Roboflow için anahtarı koda yazma, ortam değişkeni olarak ver:

```
$env:ROBOFLOW_API_KEY="anahtarın"      # PowerShell
export ROBOFLOW_API_KEY=anahtarın      # Linux/Mac
```

## Ayarlar (ortam değişkenleri)

| Değişken | Varsayılan | Anlamı |
|---|---|---|
| `CAPACITY` | 4 | Maketteki park yeri sayısı |
| `MOCK_HARDWARE` | 1 | 1: sahte kamera ve bariyer, 0: gerçek ESP32 |
| `ESP32_URL` | `http://192.168.1.50` | ESP32-CAM adresi |
| `ROBOFLOW_API_KEY` | boş | Roboflow API anahtarı |
| `DETECT_CONF` | 0.25 | Plaka tespit eşiği |
| `OCR_MIN_CONF` | 0.25 | Okuma için en düşük güven |
| `MAX_EDIT_DISTANCE` | 2 | Whitelist eşleştirmede izin verilen en fazla karakter hatası |
| `DB_PATH` | `server/parking.db` | Veritabanı dosyası |

## Uç noktalar

| Yöntem | Adres | Ne yapar |
|---|---|---|
| POST | `/entry` | Kameradan (ESP32 ya da mock) görüntü alır ve giriş kararı verir |
| POST | `/entry/upload` | Yüklenen fotoğrafla giriş dener (ESP32 gerekmez) |
| POST | `/exit?plate=34ABC123` | Çıkış simülasyonu |
| GET | `/status` | `{"occupancy", "capacity", "free", "inside": [...]}` |
| GET | `/logs?limit=20` | Son olaylar |
| GET / POST | `/auto` | Otomatik tarama durumunu gösterir, `POST /auto?enabled=false` ile kapatır |
| GET / POST / DELETE | `/plates` | Kayıtlı plakaları listele, ekle, sil |

Giriş sonuçları: `entry`, `denied` (kayıtsız ya da zaten içeride), `full`, `unreadable`, `ignored` (8 sn içinde çift okuma).

## Veritabanı

`entry_log` tablosu (Kişi C bu dosyayı salt okunur açar):

| Sütun | Anlamı |
|---|---|
| `id` | Otomatik sayı |
| `ts` | ISO 8601 yerel saat, örn. `2026-12-12T14:05:33` |
| `plate` | OCR çıktısı (okunamadıysa boş) |
| `matched` | Whitelist'teki eşleşen plaka (yoksa boş) |
| `event` | `entry`, `exit`, `denied`, `unreadable`, `full` |
| `confidence` | OCR güveni, 0-1 |
| `occupancy` | Olaydan **sonraki** doluluk |

Doluluk ayrı bir sayaçta tutulmaz, `entry_log` kayıtlarından hesaplanır.

## Hızlı deneme (ESP32 olmadan)

1. Sunucuyu başlat, `/docs` sayfasını aç.
2. `POST /plates` ile bir plaka ekle: `34ABC123`.
3. `POST /entry/upload` ile `test_images/34ABC123_0.jpg` dosyasını yükle. Sonuç `entry` olmalı.
4. `35DEF210_0.jpg` yükle. Kayıtlı olmadığı için `denied` olmalı.

Mock kamera modunda `POST /entry` çalışsın istersen `mock_images/` klasörüne birkaç fotoğraf kopyala.

Gerçek ESP32 yokken HTTP yolunu denemek için başka bir pencerede `python fake_esp32.py` çalıştır, sunucuyu `MOCK_HARDWARE=0` ve `ESP32_URL=http://127.0.0.1:9000` ile başlat. Sahte ESP32 `FOTO_KLASORU` ortam değişkenindeki klasörden fotoğraf verir (varsayılan `gercek_test`, bu repoda yok; `test_images` verilebilir).

## OCR başarı testi

Dosya adları `34ABC123_3cm.jpg` gibi olmalı (gerçek plaka, ilk `_` işaretinden öncesidir):

```
python ocr_eval.py test_images
```

Sonuç `ocr_results.csv` dosyasına yazılır. Bu test sadece tam doğru okumaları sayar. Gerçek girişte bir ya da iki karakter hatalı okunan plaka, bulanık eşleştirme sayesinde yine kabul edilebilir, bu yüzden test sonucu gerçek giriş başarısından düşük çıkar.

## ESP32 ile sözleşme (Kişi A)

| Adres | Beklenen |
|---|---|
| `GET /capture` | JPEG döner (VGA 640x480), en fazla 2 sn |
| `GET /open` | Servo açılır, yeşil LED yanar |
| `GET /close` | Servo kapanır |
| `GET /deny` | Kırmızı LED ve buzzer, bariyer kapalı kalır |

Sunucu `/open` komutundan 4 sn sonra `/close` gönderir.

## Bilinen sınırlamalar

- Küçük plakalar, gece ve yağmurlu görüntüler maket koşullarından çok daha zordur.
- Zor görüntülerde okuma CPU'da yaklaşık 8 sn sürebilir.
- Roboflow ücretsiz kotası vardır. Her fotoğraf için tek çağrı yapılır.
- Roboflow tespiti internet gerektirir. API hata verirse sunucu yeniden başlatılana kadar devre dışı kalır ve yerel yöntemler kullanılır.

## Atıf

Plaka tespit modeli: Roboflow Universe, `license-plate-detection-agqth` sürüm 3 (CC BY 4.0). OCR: EasyOCR (JaidedAI).
