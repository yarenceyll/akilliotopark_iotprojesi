#include "esp_camera.h"
#include <WiFi.h>
#include <WebServer.h>
#include <ESP32Servo.h>

const char* WIFI_ADI = "AG_ADIN";
const char* WIFI_SIFRE = "AG_SIFREN";

//buradaki değerler değişebilir servonun maketteki bağlanma şekline göre
const int KAPALI = 0;
const int ACIK   = 90;

//pin tanimlari (GPIO 12, 4 ve 16 kullanilmaz)
const int SERVO_PIN     = 13;
const int YESIL_LED_PIN = 14;
const int BUZZER_PIN    = 15;
const int KIRMIZI_LED_PIN   = 2;
const int FLASH_LED_PIN = 4; //sadece kapali tutmak icin

//buzzer modulu LOW ile otuyorsa true, HIGH ile otuyorsa false yap bunu makette bağladıktan sonra değiştirmek gerekebilir
const bool BUZZER_LOW_AKTIF = false;

// zamanlayıcılar
const unsigned long OTO_KAPANMA_MS      = 10000; //10 sn icinde /close gelmezse kapat
const unsigned long REDDETME_MS   = 1000;  //kırmızı LED + buzzer 1 sn
const unsigned long WIFI_GERIBAGLANMA_MS      = 5000;  //wifi koparsa 5 sn'de bir dene

//                           Esp32 CAM pinlerinin tanımlamaları
#define PWDN_GPIO_NUM     32
#define RESET_GPIO_NUM    -1
#define XCLK_GPIO_NUM      0
#define SIOD_GPIO_NUM     26
#define SIOC_GPIO_NUM     27
#define Y9_GPIO_NUM       35
#define Y8_GPIO_NUM       34
#define Y7_GPIO_NUM       39
#define Y6_GPIO_NUM       36
#define Y5_GPIO_NUM       21
#define Y4_GPIO_NUM       19
#define Y3_GPIO_NUM       18
#define Y2_GPIO_NUM        5
#define VSYNC_GPIO_NUM    25
#define HREF_GPIO_NUM     23
#define PCLK_GPIO_NUM     22


WebServer server(80);
Servo bariyerServo;

bool kameraHazir = false;
bool bariyerAcik = false;
unsigned long bariyerAcilmaZamani = 0;

bool redAktif = false;
unsigned long redBasi = 0;

unsigned long sonWifiDeneme = 0;

void setBuzzer(bool acik) {
  if (BUZZER_LOW_AKTIF) {
    digitalWrite(BUZZER_PIN, acik ? LOW : HIGH);
  } else {
    digitalWrite(BUZZER_PIN, acik ? HIGH : LOW);
  }
}

void reddiDurdur() {
  digitalWrite(KIRMIZI_LED_PIN, LOW);
  setBuzzer(false);
  redAktif = false;
}

void bariyeriKapat() {
  bariyerServo.write(KAPALI);
  digitalWrite(YESIL_LED_PIN, LOW);
  bariyerAcik = false;
}

void bariyeriAc() {
  reddiDurdur();
  bariyerServo.write(ACIK);
  digitalWrite(YESIL_LED_PIN, HIGH);
  bariyerAcik = true;
  bariyerAcilmaZamani = millis();
}

bool kamerayiBaslat() {
  camera_config_t config = {};
  config.ledc_channel = LEDC_CHANNEL_0;
  config.ledc_timer   = LEDC_TIMER_0;
  config.pin_d0       = Y2_GPIO_NUM;
  config.pin_d1       = Y3_GPIO_NUM;
  config.pin_d2       = Y4_GPIO_NUM;
  config.pin_d3       = Y5_GPIO_NUM;
  config.pin_d4       = Y6_GPIO_NUM;
  config.pin_d5       = Y7_GPIO_NUM;
  config.pin_d6       = Y8_GPIO_NUM;
  config.pin_d7       = Y9_GPIO_NUM;
  config.pin_xclk     = XCLK_GPIO_NUM;
  config.pin_pclk     = PCLK_GPIO_NUM;
  config.pin_vsync    = VSYNC_GPIO_NUM;
  config.pin_href     = HREF_GPIO_NUM;
  config.pin_sccb_sda = SIOD_GPIO_NUM;
  config.pin_sccb_scl = SIOC_GPIO_NUM;
  config.pin_pwdn     = PWDN_GPIO_NUM;
  config.pin_reset    = RESET_GPIO_NUM;
  config.xclk_freq_hz = 20000000;
  config.pixel_format = PIXFORMAT_JPEG;
  config.frame_size   = FRAMESIZE_VGA; // 640x480
  config.jpeg_quality = 11;            // 10-12 arasi
  config.fb_count     = 1;
  config.grab_mode    = CAMERA_GRAB_WHEN_EMPTY;
  config.fb_location  = psramFound() ? CAMERA_FB_IN_PSRAM : CAMERA_FB_IN_DRAM;

  esp_err_t hata = esp_camera_init(&config);
  if (hata != ESP_OK) {
    Serial.printf("[HATA] Kamera baslatilamadi: 0x%x\n", hata);
    return false;
  }
  Serial.println("[OK] Kamera hazir.");     //vga kamera (640x480) çözünürlükte foto çeken kameradır, biz de onu kullanıyoruz
  return true;
}

void wifiBaglan() {
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_ADI, WIFI_SIFRE);
  Serial.print("[WIFI] Baglaniliyor");

  unsigned long start = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - start < 15000) {
    delay(500);
    Serial.print(".");
  }

  if (WiFi.status() == WL_CONNECTED) {
    Serial.printf("\n[OK] Wifi baglandi. IP: %s\n", WiFi.localIP().toString().c_str());
  } else {
    Serial.println("\n[UYARI] Ilk baglanti basarisiz, arka planda tekrar denenecek.");
  }
}

//                        HTTP endpointleri
void fotografIstegi() {
  if (!kameraHazir) {
    Serial.println("[HATA] /capture: Kamera hazir degil.");
    server.send(503, "application/json", "{\"ok\":false,\"error\":\"camera_not_ready\"}");
    return;
  }

  //tamponda kalan eski kareyi at, yeni kareyi al
  camera_fb_t* oldfb = esp_camera_fb_get();
  if (oldfb) {
    esp_camera_fb_return(oldfb);
  }

  camera_fb_t* fb = esp_camera_fb_get();
  if (!fb) {
    Serial.println("[HATA] /capture: Kare yakalanamadi.");
    server.send(503, "application/json", "{\"ok\":false,\"error\":\"capture_failed\"}");
    return;
  }

  server.setContentLength(fb->len);
  server.send(200, "image/jpeg", "");
  server.sendContent_P((const char*)fb->buf, fb->len);

  esp_camera_fb_return(fb);
}

void acmaIstegi() {
  bariyeriAc();
  Serial.println("[BARIYER] Acildi (/open)");
  server.send(200, "application/json", "{\"ok\":true}");
}

void kapamaIstegi() {
  bariyeriKapat();
  Serial.println("[BARIYER] Kapandi (/close)");
  server.send(200, "application/json", "{\"ok\":true}");
}

void redIstegi() {
  if (bariyerAcik) {
    bariyeriKapat();
  }
  digitalWrite(KIRMIZI_LED_PIN, HIGH);
  setBuzzer(true);
  redAktif = true;
  redBasi = millis();
  Serial.println("[RED] izinsiz giris (/deny)");
  server.send(200, "application/json", "{\"ok\":true}");
}

void durumIstegi() {
  String json = "{\"barrier\":\"";
  json += bariyerAcik ? "open" : "closed";
  json += "\",\"rssi\":";
  json += String(WiFi.RSSI());
  json += ",\"uptime\":";
  json += String(millis() / 1000);
  json += "}";
  server.send(200, "application/json", json);
}

void setup() {
  Serial.begin(115200);
  Serial.println("\n--- ESP32-CAM Akilli Otopark Baslatiliyor ---");

  pinMode(FLASH_LED_PIN, OUTPUT);
  digitalWrite(FLASH_LED_PIN, LOW); //flaş kesinlikle kapali

  pinMode(YESIL_LED_PIN, OUTPUT);
  pinMode(KIRMIZI_LED_PIN, OUTPUT);
  pinMode(BUZZER_PIN, OUTPUT);
  digitalWrite(YESIL_LED_PIN, LOW);
  digitalWrite(KIRMIZI_LED_PIN, LOW);
  setBuzzer(false);

  //önce kamera (Timer 0), sonra servo (Timer 2)
  kameraHazir = kamerayiBaslat();

  ESP32PWM::allocateTimer(2);
  bariyerServo.setPeriodHertz(50);
  bariyerServo.attach(SERVO_PIN, 500, 2400);
  bariyeriKapat();

  wifiBaglan();

  server.on("/capture", HTTP_GET, fotografIstegi);
  server.on("/open",    HTTP_GET, acmaIstegi);
  server.on("/close",   HTTP_GET, kapamaIstegi);
  server.on("/deny",    HTTP_GET, redIstegi);
  server.on("/status",  HTTP_GET, durumIstegi);
  server.begin();
  Serial.println("[OK] HTTP sunucu port 80'de baslatildi.");
}

void loop() {
  unsigned long anlik_zaman = millis();

  //wifi koptuysa yeniden baglan
  if (WiFi.status() != WL_CONNECTED && (anlik_zaman - sonWifiDeneme >= WIFI_GERIBAGLANMA_MS)) {
    sonWifiDeneme = anlik_zaman;
    Serial.println("[WIFI] baglanti koptu, yeniden baglaniliyor...");
    WiFi.disconnect();
    WiFi.begin(WIFI_ADI, WIFI_SIFRE);
  }

  //10 sn sonra otomatik bariyeri kapatır açık kalmasın diye
  if (bariyerAcik && (anlik_zaman - bariyerAcilmaZamani >= OTO_KAPANMA_MS)) {
    bariyeriKapat();
    Serial.println("[BARIYER] acik kaldi, otomatik kapatildi.");
  }

  //reddedildikten 1sn sonra buzzer ve kırmızı ledi durdur
  if (redAktif && (anlik_zaman - redBasi >= REDDETME_MS)) {
    reddiDurdur();
  }

  server.handleClient();
}