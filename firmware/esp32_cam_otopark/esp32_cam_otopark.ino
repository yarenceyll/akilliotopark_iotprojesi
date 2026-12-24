#include "esp_camera.h"

#include <WiFi.h>

#include <WebServer.h>

#include <ESP32Servo.h>

#include "img_converters.h"


// Yüklemeden önce kendi ağ bilgilerinizi girin; gerçek şifre depoya eklenmemelidir.

const char* WIFI_ADI = "AG_ADIN";

const char* WIFI_SIFRE = "AG_SIFREN";


// Servo bariyer açıları (derece)

const int KAPALI = 130;

const int ACIK = 40;


// Pin tanımları

const int SERVO_PIN = 13;

const int YESIL_LED_PIN = 14;

const int BUZZER_PIN = 15;

const int KIRMIZI_LED_PIN = 2;

const int FLASH_LED_PIN = 4; // flash LED kullanılmaz, sürekli kapalı tutulur

const int IR_PIN = 3; // ESP32-CAM üzerindeki U0R pini


const bool BUZZER_LOW_AKTIF = true;

const bool IR_LOW_AKTIF = true; // IR modülü cisim algılayınca LOW verir; ters çalışan modüllerde false yapılır


// Zamanlayıcılar

const unsigned long OTO_KAPANMA_MS = 10000;

const unsigned long REDDETME_MS = 1000;

const unsigned long WIFI_GERIBAGLANMA_MS = 5000;

const unsigned long IR_DEBOUNCE_MS = 150;
const unsigned long CIKIS_KAPANMA_GECIKMESI_MS = 2000; // Araç IR sensöründen ayrıldıktan 2 sn sonra bariyer kapanır
const unsigned long CIKIS_COOLDOWN_MS = 1500;          // Kapanıştan hemen sonra yeniden tetiklenmeyi önler


// ESP32-CAM (AI Thinker) kamera pinleri

#define PWDN_GPIO_NUM 32

#define RESET_GPIO_NUM -1

#define XCLK_GPIO_NUM 0

#define SIOD_GPIO_NUM 26

#define SIOC_GPIO_NUM 27

#define Y9_GPIO_NUM 35

#define Y8_GPIO_NUM 34

#define Y7_GPIO_NUM 39

#define Y6_GPIO_NUM 36

#define Y5_GPIO_NUM 21

#define Y4_GPIO_NUM 19

#define Y3_GPIO_NUM 18

#define Y2_GPIO_NUM 5

#define VSYNC_GPIO_NUM 25

#define HREF_GPIO_NUM 23

#define PCLK_GPIO_NUM 22


WebServer server(80);

Servo bariyerServo;


bool kameraHazir = false;

esp_err_t kameraHataKodu = ESP_OK;

bool bariyerAcik = false;

int mevcutAci = KAPALI;

unsigned long bariyerAcilmaZamani = 0;


bool redAktif = false;

unsigned long redBasi = 0;


bool aracAlgilandi = false;

bool sonHamIrDurumu = false;

unsigned long irDegisimZamani = 0;

// Çıkış (IR) durumu
unsigned long cikisSayaci = 0;      // /status yanıtında exit_count olarak sunucuya iletilir
bool cikisModu = false;             // bariyer çıkış için açıldıysa true
unsigned long irBosalmaZamani = 0;  // aracın IR sensöründen ayrıldığı an
unsigned long sonCikisKapanma = 0;


unsigned long sonWifiDeneme = 0;


void setBuzzer(bool acik) {

if (BUZZER_LOW_AKTIF) {

digitalWrite(BUZZER_PIN, acik ? LOW : HIGH);

} else {

digitalWrite(BUZZER_PIN, acik ? HIGH : LOW);

}

}


bool hamIrOku() {

int deger = digitalRead(IR_PIN);

return IR_LOW_AKTIF ? (deger == LOW) : (deger == HIGH);

}


void irGuncelle(unsigned long simdi) {

bool anlikHam = hamIrOku();

if (anlikHam != sonHamIrDurumu) {

sonHamIrDurumu = anlikHam;

irDegisimZamani = simdi;

}

if ((simdi - irDegisimZamani >= IR_DEBOUNCE_MS) && (aracAlgilandi != sonHamIrDurumu)) {

aracAlgilandi = sonHamIrDurumu;

Serial.println(aracAlgilandi ? "[IR] Arac algilandi." : "[IR] Giris bos.");

if (aracAlgilandi) {
  // Çıkış yapan araç: bariyer kapalıysa yeşil LED yanar, bariyer açılır ve çıkış sayacı artar
  if (!bariyerAcik && (simdi - sonCikisKapanma >= CIKIS_COOLDOWN_MS)) {
    reddiDurdur();
    digitalWrite(YESIL_LED_PIN, HIGH);
    bariyerAcik = true;
    cikisModu = true;
    cikisSayaci++;
    Serial.printf("[CIKIS] Arac cikiyor, bariyer aciliyor (exit_count=%lu)\n", cikisSayaci);
    servoyuYavasGotur(ACIK);
    bariyerAcilmaZamani = millis();
  }
} else if (cikisModu) {
  irBosalmaZamani = simdi;
}

}

// Çıkış modunda araç IR sensöründen ayrıldıktan sonra bariyeri kapat
if (cikisModu && bariyerAcik && !aracAlgilandi && irBosalmaZamani != 0 &&
    (simdi - irBosalmaZamani >= CIKIS_KAPANMA_GECIKMESI_MS)) {
  bariyeriKapat();
  Serial.println("[CIKIS] Arac gecti, bariyer kapandi.");
}

}


void reddiDurdur() {

digitalWrite(KIRMIZI_LED_PIN, LOW);

setBuzzer(false);

redAktif = false;

}


void servoyuYavasGotur(int hedefAci) {

if (mevcutAci == hedefAci) return;

int adim = (hedefAci > mevcutAci) ? 2 : -2;

while (mevcutAci != hedefAci) {

mevcutAci += adim;

if ((adim > 0 && mevcutAci > hedefAci) || (adim < 0 && mevcutAci < hedefAci)) {

mevcutAci = hedefAci;

}

bariyerServo.write(mevcutAci);

delay(25);

}

delay(50); // Besleme geriliminin toparlanması için kısa bekleme

}


void bariyeriKapat() {

digitalWrite(YESIL_LED_PIN, LOW);

servoyuYavasGotur(KAPALI);

bariyerAcik = false;

if (cikisModu) sonCikisKapanma = millis();

cikisModu = false;

irBosalmaZamani = 0;

}


bool kamerayiBaslat() {

camera_config_t config = {};

config.ledc_channel = LEDC_CHANNEL_0;

config.ledc_timer = LEDC_TIMER_0;

config.pin_d0 = Y2_GPIO_NUM;

config.pin_d1 = Y3_GPIO_NUM;

config.pin_d2 = Y4_GPIO_NUM;

config.pin_d3 = Y5_GPIO_NUM;

config.pin_d4 = Y6_GPIO_NUM;

config.pin_d5 = Y7_GPIO_NUM;

config.pin_d6 = Y8_GPIO_NUM;

config.pin_d7 = Y9_GPIO_NUM;

config.pin_xclk = XCLK_GPIO_NUM;

config.pin_pclk = PCLK_GPIO_NUM;

config.pin_vsync = VSYNC_GPIO_NUM;

config.pin_href = HREF_GPIO_NUM;

config.pin_sccb_sda = SIOD_GPIO_NUM;

config.pin_sccb_scl = SIOC_GPIO_NUM;

config.pin_pwdn = PWDN_GPIO_NUM;

config.pin_reset = RESET_GPIO_NUM;

config.xclk_freq_hz = 20000000;

config.pixel_format = PIXFORMAT_RGB565;

config.frame_size = FRAMESIZE_VGA; // 640x480; daha düşük çözünürlükler plaka okuma için yetersiz kalır

config.fb_count = psramFound() ? 2 : 1;

config.grab_mode = psramFound() ? CAMERA_GRAB_LATEST : CAMERA_GRAB_WHEN_EMPTY;

config.fb_location = psramFound() ? CAMERA_FB_IN_PSRAM : CAMERA_FB_IN_DRAM;


kameraHataKodu = esp_camera_init(&config);

if (kameraHataKodu != ESP_OK) {

Serial.printf("[HATA] Kamera baslatilamadi: 0x%x\n", kameraHataKodu);

return false;

}

Serial.println("[OK] Kamera hazir.");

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

WiFi.setSleep(false); // HTTP gecikmesini azaltır

WiFi.setTxPower(WIFI_POWER_11dBm); // Servo hareketinde gerilim düşmesi (brownout) riskini azaltır

Serial.println("\n[OK] Wifi baglandi.\n");

Serial.print("IP Adresi: ");

Serial.println(WiFi.localIP());

} else {

Serial.println("\n[UYARI] Ilk baglanti basarisiz, arka planda tekrar denenecek.");

Serial.println(WiFi.status());

}

}


void fotografIstegi() {

if (!kameraHazir) {

char hataJson[96];

snprintf(hataJson, sizeof(hataJson),

"{\"ok\":false,\"error\":\"camera_not_ready\",\"code\":\"0x%x\"}",

(unsigned int)kameraHataKodu);

server.send(503, "application/json", hataJson);

return;

}


unsigned long t0 = millis();

if (!psramFound()) {

camera_fb_t* oldfb = esp_camera_fb_get();

if (oldfb) esp_camera_fb_return(oldfb);

}


camera_fb_t* fb = esp_camera_fb_get();

unsigned long t1 = millis();

if (!fb) {

server.send(503, "application/json", "{\"ok\":false,\"error\":\"capture_failed\"}");

return;

}


if (fb->format == PIXFORMAT_JPEG) {

server.sendHeader("Connection", "close");

server.setContentLength(fb->len);

server.send(200, "image/jpeg", "");

server.sendContent_P((const char*)fb->buf, fb->len);

esp_camera_fb_return(fb);

return;

}


uint8_t* jpg_buf = nullptr;

size_t jpg_len = 0;

bool donusturuldu = frame2jpg(fb, 80, &jpg_buf, &jpg_len);

esp_camera_fb_return(fb);

unsigned long t2 = millis();


if (!donusturuldu || !jpg_buf || jpg_len == 0) {

if (jpg_buf) free(jpg_buf);

server.send(500, "application/json", "{\"ok\":false,\"error\":\"jpg_convert_failed\"}");

return;

}


server.sendHeader("Connection", "close");

server.setContentLength(jpg_len);

server.send(200, "image/jpeg", "");

server.sendContent_P((const char*)jpg_buf, jpg_len);

free(jpg_buf);

unsigned long t3 = millis();


Serial.printf("[CAPTURE] yakalama:%lu ms | jpeg:%lu ms | gonderme:%lu ms | boyut:%u B\n",

t1 - t0, t2 - t1, t3 - t2, (unsigned int)jpg_len);

}


void acmaIstegi() {

reddiDurdur();

digitalWrite(YESIL_LED_PIN, HIGH);

bariyerAcik = true;

bariyerAcilmaZamani = millis();

Serial.println("[BARIYER] Acildi (/open)");

server.sendHeader("Connection", "close");

server.send(200, "application/json", "{\"ok\":true}");

delay(150); // Servo hareketinden önce HTTP yanıtının gönderilmesini bekler

servoyuYavasGotur(ACIK);

bariyerAcilmaZamani = millis();

}


void kapamaIstegi() {

Serial.println("[BARIYER] Kapandi (/close)");

server.sendHeader("Connection", "close");

server.send(200, "application/json", "{\"ok\":true}");

delay(150);

bariyeriKapat();

}


void redIstegi() {

digitalWrite(KIRMIZI_LED_PIN, HIGH);

setBuzzer(true);

redAktif = true;

redBasi = millis();

Serial.println("[RED] izinsiz giris (/deny)");

server.sendHeader("Connection", "close");

server.send(200, "application/json", "{\"ok\":true}");

if (bariyerAcik) {

delay(150);

bariyeriKapat();

}

}


void durumIstegi() {

String json = "{\"barrier\":\"";

json += bariyerAcik ? "open" : "closed";

json += "\",\"car_detected\":";

json += aracAlgilandi ? "true" : "false";

json += ",\"exit_count\":";

json += String(cikisSayaci);

json += ",\"rssi\":";

json += String(WiFi.RSSI());

json += ",\"uptime\":";

json += String(millis() / 1000);

json += "}";

server.send(200, "application/json", json);

}


void setup() {

// Brownout dedektörü varsayılan olarak açık bırakılmıştır. Gerekirse şu satırla kapatılabilir:

// WRITE_PERI_REG(RTC_CNTL_BROWN_OUT_REG, 0);


Serial.begin(115200);

Serial.println("\n--- ESP32-CAM Akilli Otopark Baslatiliyor ---");


pinMode(FLASH_LED_PIN, OUTPUT);

digitalWrite(FLASH_LED_PIN, LOW);


pinMode(YESIL_LED_PIN, OUTPUT);

pinMode(KIRMIZI_LED_PIN, OUTPUT);

pinMode(BUZZER_PIN, OUTPUT);

digitalWrite(YESIL_LED_PIN, LOW);

digitalWrite(KIRMIZI_LED_PIN, LOW);

setBuzzer(false);


// U0R (IO3) pini Serial.begin sonrasında dijital giriş yapılır (seri çıkış çalışmaya devam eder)

pinMode(IR_PIN, INPUT);

sonHamIrDurumu = hamIrOku();

aracAlgilandi = sonHamIrDurumu;


kameraHazir = kamerayiBaslat();

wifiBaglan();


// Servo, Wi-Fi bağlantısından sonra başlatılır

ESP32PWM::allocateTimer(2);

bariyerServo.setPeriodHertz(50);

int servoKanal = bariyerServo.attach(SERVO_PIN, 500, 2400);
Serial.printf("[SERVO] attach kanal: %d (negatifse servo baglanamadi)\n", servoKanal);

bariyerServo.write(KAPALI);

mevcutAci = KAPALI;


server.on("/capture", HTTP_GET, fotografIstegi);

server.on("/open", HTTP_GET, acmaIstegi);

server.on("/close", HTTP_GET, kapamaIstegi);

server.on("/deny", HTTP_GET, redIstegi);

server.on("/status", HTTP_GET, durumIstegi);

server.begin();

Serial.println("[OK] HTTP sunucu port 80'de baslatildi.");

}


void loop() {

unsigned long anlik_zaman = millis();


irGuncelle(anlik_zaman);


if (WiFi.status() != WL_CONNECTED && (anlik_zaman - sonWifiDeneme >= WIFI_GERIBAGLANMA_MS)) {

sonWifiDeneme = anlik_zaman;

Serial.println("[WIFI] baglanti koptu, yeniden baglaniliyor...");

WiFi.disconnect();

WiFi.begin(WIFI_ADI, WIFI_SIFRE);

}


if (bariyerAcik && !(cikisModu && aracAlgilandi) && (anlik_zaman - bariyerAcilmaZamani >= OTO_KAPANMA_MS)) {

bariyeriKapat();

Serial.println("[BARIYER] acik kaldi, otomatik kapatildi.");

}


if (redAktif && (anlik_zaman - redBasi >= REDDETME_MS)) {

reddiDurdur();

}


server.handleClient();

}