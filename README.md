# Edge-AI Destekli Akıllı Otopark ve Doluluk Ön-Kestirim Platformu

Maket ölçeğinde bir akıllı otopark prototipi. Giriş kapısındaki ESP32-CAM aracın plakasını görüntüler, sunucu plakayı okuyup kayıtlı olup olmadığına karar verir ve bariyer buna göre açılır ya da kırmızı LED ve buzzer devreye girer. Tüm olaylar SQLite'a yazılır, panel anlık doluluğu gösterir ve sentetik geçmiş verilerden gelecek saatler için doluluk tahmini üretir.


## Sistem mimarisi

```mermaid
flowchart LR
    CAM["ESP32-CAM<br/>kamera + servo + LED/buzzer"]
    SRV["FastAPI sunucu<br/>server/"]
    DET["Plaka tespiti<br/>YOLO / Roboflow"]
    OCR["EasyOCR<br/>+ biçim düzeltme"]
    DB[("SQLite<br/>parking.db")]
    PNL["Streamlit paneli<br/>analytics/"]
    PRO["Prophet<br/>doluluk tahmini"]

    CAM -- "GET /capture (JPEG)" --> SRV
    SRV --> DET --> OCR
    OCR -- "whitelist kararı" --> SRV
    SRV -- "GET /open /close /deny" --> CAM
    SRV -- "olay kaydı" --> DB
    DB -- "salt okunur" --> PNL
    PNL --- PRO
    PNL -- "GET /status /logs, POST /exit" --> SRV
```

Aracın girişte izlediği yol:

1. Sunucu ESP32-CAM'den düzenli aralıklarla görüntü alır, araç kapıya geldiğinde görüntüyü işler.
2. Plaka bölgesi bulunur ve OCR ile okunur.
3. Plaka kayıtlı plakalar listesiyle (whitelist) karşılaştırılır.
4. Kayıtlıysa bariyer açılır ve 4 saniye sonra kapanır, değilse kırmızı LED ve buzzer çalışır.
5. Olay `entry_log` tablosuna yazılır, panel anlık doluluğu günceller.

Çıkışta IR sensör aracı algılar, ESP32 bariyeri açar ve sunucu çıkışı kaydeder. Çıkışta plaka okunmaz; en uzun süredir içeride olan araç çıkmış sayılır.

## Depo yapısı

```
.
├── firmware/    ESP32-CAM kodu: kamera, servo, LED, buzzer (Kişi A)
├── server/      FastAPI, plaka tespiti ve OCR, whitelist, SQLite (Kişi B)
├── analytics/   Sentetik veri, Prophet tahmini, Streamlit paneli (Kişi C)
├── docs/        Proje raporu
└── README.md
```

Her klasörün kendi `README.md` dosyasında ayrıntılı kurulum ve kullanım vardır.

## Hızlı başlangıç

ESP32 olmadan da denenebilir, sunucu sahte donanım moduyla başlar.

**1. Sunucu** (`server/`)

```
cd server
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
uvicorn main:app --host 0.0.0.0 --port 8000
```

Swagger arayüzü: http://localhost:8000/docs. Roboflow ile plaka tespiti için `ROBOFLOW_API_KEY` ortam değişkeni verilir; anahtar yoksa yerel yöntemler kullanılır. Ayrıntılar `server/README.md` içinde.

**2. Panel** (`analytics/`), ayrı bir terminalde

```
cd analytics
pip install -r requirements.txt
streamlit run app.py
```

Panel canlı veriyi sunucudan, sunucuya ulaşamazsa `server/parking.db` dosyasından okur. Tahmin bölümü 30 günlük sentetik veriyi (`sim.db`) kullanır. Sunucu olmadan denemek için `app.py` içindeki `DB_PATH` değişkeni `sim.db` yapılır.

## Ekip

| Rol | Sorumluluk | Kişi |
|---|---|---|
| Kişi A | Gömülü sistem: ESP32-CAM firmware, servo, LED/buzzer, güç | Serinay Kuyu |
| Kişi B | Yapay zeka ve backend: plaka tespiti, OCR, whitelist, FastAPI, SQLite | Yaren Naz Kahyaoğlu |
| Kişi C | Veri ve analitik: sentetik veri, Prophet, Streamlit paneli, repo | Yaren Ceylan |

## Sistemin sundukları

| Bileşen | İşlev |
|---|---|
| ESP32-CAM firmware | Görüntü yakalama, servo bariyer, LED ve buzzer kontrolü, IR sensörle çıkış algılama |
| Sunucu | Otomatik kamera taraması, plaka tespiti, OCR, whitelist kontrolü, bariyer kararı ve olay kaydı |
| Sunucu ile ESP32 entegrasyonu | HTTP üzerinden görüntü alma, bariyer ve ret komutları, çıkış sayacının izlenmesi |
| Analitik | Sentetik veri üretimi, Prophet ile doluluk tahmini, anlık doluluğu gösteren Streamlit paneli |
| Proje raporu | `docs/IOTProje_Rapor.docx` |

Gerçek ESP32 ile çalıştırma adımları `firmware/README.md` dosyasındadır.

## Veri hakkında not

Tahmin modeli 30 günlük **sentetik** veriyle (`analytics/sim.db`) eğitilmiştir. Gerçek saha verisi toplamak mümkün olmadığı için sistemin gerçek veriyle nasıl çalışacağını göstermek amacıyla üretilmiştir. Canlı demo sırasında oluşan olaylar `server/parking.db` içine yazılır.

## Kullanılan teknolojiler

- **Gömülü:** ESP32-CAM, SG90 servo, Arduino çerçevesi
- **Yapay zeka:** YOLO tabanlı plaka tespiti (Roboflow, Ultralytics YOLOv8), EasyOCR, OpenCV
- **Backend:** Python, FastAPI, SQLite
- **Analitik:** pandas, Prophet, Streamlit, Plotly


## Üçüncü taraf bileşenler

- Plaka tespit modeli: Roboflow Universe, `license-plate-detection-agqth` sürüm 3, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
- OCR: [EasyOCR](https://github.com/JaidedAI/EasyOCR) (JaidedAI).
- Tahmin: [Prophet](https://facebook.github.io/prophet/).
