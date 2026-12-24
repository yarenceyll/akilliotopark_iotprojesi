# Firmware (ESP32-CAM)

ESP32-CAM, sunucudan gelen HTTP isteklerine göre fotoğraf çeker, servoyu (bariyer), LED'leri ve buzzer'ı sürer. Karar sunucuda verilir, ESP32 sadece komutu uygular.

Kod: `esp32_cam_otopark/esp32_cam_otopark.ino`

## Uç noktalar

| İstek | Görev |
|---|---|
| `GET /capture` | JPEG fotoğraf (640x480) döner |
| `GET /open` | Bariyeri açar, yeşil LED yanar. 10 sn içinde `/close` gelmezse kendiliğinden kapanır |
| `GET /close` | Bariyeri kapatır, yeşil LED söner |
| `GET /deny` | Kırmızı LED + buzzer 1 sn. Bariyer kapalı kalır |
| `GET /status` | Bariyer durumu, IR araç algılama, çıkış sayacı, Wi-Fi sinyali, çalışma süresi (JSON) |

`/open`, `/close`, `/deny` yanıtı `{"ok":true}` olur. Sunucu tarafı: `server/hardware.py`.

## Pin bağlantıları

| Parça | GPIO | Not |
|---|---|---|
| Servo sinyal | 13 | Servo gücü ayrı 5 V hattan, GND ortak |
| Yeşil LED | 14 | 220 Ω dirençle, giriş izni |
| Buzzer | 15 | Ret sinyali. Çalışmazsa koddaki `BUZZER_LOW_AKTIF` değerini değiştir |
| Kırmızı LED | 2 | 220 Ω dirençle, ret |
| Flash LED | 4 | Sürekli kapalı tutulur |
| IR sensör | 3 (U0R) | Çıkan aracı algılar, bariyeri açar ve çıkış sayacını artırır |

GPIO 12 ve 16 kullanılmaz (boot ve PSRAM pinleri). Servo besleme hattına 1000 µF kondansatör bağlanır, yoksa servo hareket edince kart resetlenir.

## Yükleme

1. Arduino IDE'ye ESP32 kart paketini kur, kütüphane olarak **ESP32Servo**'yu ekle.
2. Kart: **AI Thinker ESP32-CAM**.
3. `esp32_cam_otopark.ino` içinde `WIFI_ADI` ve `WIFI_SIFRE` değerlerini kendi ağınla değiştir. **Gerçek şifreyi commit'leme.**
4. FTDI ile bağla, GPIO 0'ı GND'ye çekip Reset'e bas, yükle. Sonra GPIO 0'ı çıkarıp tekrar Reset'e bas (taban kartında gerekmez).
5. Seri monitörde (115200) IP adresini oku.

## Deneme

Tarayıcıdan `http://<IP>/capture`, `/open`, `/close`, `/deny` adreslerini dene. Sonra sunucuyu gerçek donanımla başlat:

```
set MOCK_HARDWARE=0
set ESP32_URL=http://<IP>
uvicorn main:app --host 0.0.0.0 --port 8000
```

ESP32 ve bilgisayar aynı Wi-Fi ağında olmalı.
