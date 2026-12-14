import requests

ESP32_URL = "http://xxx.x.x.x:xxxx"     #hardware gfelince ordan ip alıncak

def fotografi_al() ->bytes|None :       #esp32'nin kamerasından jpeg formatındaki görüntüyü alır
    try:
        res = requests.get(f"{ESP32_URL}/capture", timeout=2.5)
        if res.status_code == 200:
            return res.content
        print(f"[HATA] /capture durum kodu: {res.status_code}")
    except requests.RequestException as e:
        print(f"[HATA] /capture baglanti sorunu: {e}")
    return None

def bariyeri_ac() -> bool:
    try:
        res = requests.get(f"{ESP32_URL}/open", timeout=1.0)
        return res.status_code == 200 and res.json().get("ok", False)
    except requests.RequestException as e:
        print(f"[HATA] /open baglanti sorunu: {e}")
        return False

def bariyeri_kapat() ->bool:
    try:
        res = requests.get(f"{ESP32_URL}/close", timeout=1.0)
        return res.status_code == 200 and res.json().get("ok", False)
    except requests.RequestException as e:
        print(f"[HATA] /close baglanti sorunu: {e}")
        return False

def izin_verme() ->bool:        #giriş izni yokken kırmızı led + buzzer
    try:
        res = requests.get(f"{ESP32_URL}/deny", timeout=1.0)
        return res.status_code == 200 and res.json().get("ok", False)
    except requests.RequestException as e:
        print(f"[HATA] /deny baglanti sorunu: {e}")
        return False