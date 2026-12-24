# analytics/: sentetik veri, doluluk tahmini ve panel (Kişi C)

Bu klasör otoparkın doluluk verisini üretir, geleceğe dönük tahmin yapar ve Streamlit paneliyle gösterir.

## Dosyalar

| Dosya | Görevi |
|---|---|
| `generate_sim.py` | 30 günlük sentetik `entry_log` verisi üretir (`sim.db`) |
| `forecast.py` | Saatlik doluluk serisini çıkarır, Prophet ile 7 günlük tahmin ve MAE hesaplar |
| `app.py` | Streamlit paneli: anlık doluluk, son olaylar, tahmin grafiği, çıkış butonu |
| `sim.db` | Üretilmiş sentetik veri (Poisson geliş, 1-4 saat kalış, Cuma öğlen yoğunluğu) |

## Kurulum ve çalıştırma

```
cd analytics
pip install -r requirements.txt
python generate_sim.py       # sim.db'yi yeniden üretmek istersen
python forecast.py           # tahmin, MAE ve demo cümlesini terminale yazar
streamlit run app.py         # paneli açar
```

Panel her 3 saniyede bir yenilenir. Önce sunucuya (`http://localhost:8000/status`, `/logs`) bağlanmayı dener, ulaşamazsa veritabanını salt okunur açıp oradan okur.

## Veri kaynakları

`app.py` başındaki iki değişken kaynakları belirler:

| Değişken | Ne için | Varsayılan |
|---|---|---|
| `DB_PATH` | Canlı kısım: anlık doluluk, son olaylar, çıkış butonu | `../server/parking.db` |
| `FORECAST_DB_PATH` | Prophet tahmini | `sim.db` |

Sunucu olmadan denemek için yalnızca `DB_PATH` değeri `sim.db` yapılır. Tahmin her zaman sentetik veriden hesaplanır, çünkü canlı veritabanında demo sırasında yalnızca birkaç satır olur ve bununla anlamlı bir model eğitilemez.

## Veritabanı şeması

`sim.db`, sunucunun `entry_log` tablosuyla aynı sütun adlarını ve olay türlerini kullanır (`entry`, `exit`, `denied`, `unreadable`, `full`). Panelin ve tahminin kullandığı sütunlar `ts`, `plate`, `event` ve `occupancy`'dir. `sim.db`'de `matched` sütunu 0/1 değeri tutar, sunucuda ise eşleşen plakanın metnidir. Panel bu sütunu sadece tabloda gösterir.

## Notlar

- Veri sentetiktir, gerçek saha verisi değildir.
- 48 saatten az geçmiş veri varsa tahmin hesaplanmaz, panel bilgi mesajı gösterir.
