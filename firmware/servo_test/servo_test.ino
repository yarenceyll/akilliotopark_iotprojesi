// Servo donanım testi: kamera ve Wi-Fi kullanılmaz, yalnızca servo çalıştırılır.
// Yükledikten sonra Serial Monitor 115200 baud ile açılır. Servo 3 sn arayla 40 ve 130 derece arasında hareket etmelidir.
// Servo hareket etmiyorsa kablolama, 5V besleme, ortak GND ve servo kontrol edilmelidir.
#include <ESP32Servo.h>

const int SERVO_PIN = 13;
Servo s;

void setup() {
  Serial.begin(115200);
  ESP32PWM::allocateTimer(2);
  s.setPeriodHertz(50);
  int ch = s.attach(SERVO_PIN, 500, 2400);
  Serial.printf("\n[SERVO TEST] attach sonucu (kanal): %d  (negatifse attach basarisiz)\n", ch);
}

void loop() {
  Serial.println("[SERVO TEST] 40 derece");
  s.write(40);
  delay(3000);
  Serial.println("[SERVO TEST] 130 derece");
  s.write(130);
  delay(3000);
}
