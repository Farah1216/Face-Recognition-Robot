#include <Arduino.h>
#include <LedControl.h>
#include <Servo.h>

// ================= PIN CONFIGURATION =================
#define DIN_PIN 11
#define CLK_PIN 12

#define LEFT_CS  9
#define RIGHT_CS 8
#define MOUTH_CS 10

LedControl leftEye(DIN_PIN, CLK_PIN, LEFT_CS, 1);
LedControl rightEye(DIN_PIN, CLK_PIN, RIGHT_CS, 1);
LedControl mouth(DIN_PIN, CLK_PIN, MOUTH_CS, 1);

// ================= SERVOS =================
Servo servo4;
Servo servo5;
Servo servo6;
Servo servo7;

const int S4_REST = 0,  S4_MOVE = 90;
const int S5_REST = 90, S5_MOVE = 0;
const int S6_REST = 10, S6_MOVE = 70;
const int S7_REST = 90, S7_MOVE = 0;

const int STEP_DELAY = 8;

int pos4 = S4_REST;
int pos5 = S5_REST;
int pos6 = S6_REST;
int pos7 = S7_REST;

// ===== HEAD =====
Servo servoHead;
const int HEAD_PIN = 13;
const int HEAD_DEFAULT = 60;

const int UNKNOWN_MIN = 30, UNKNOWN_MAX = 90;
const int ABSENT_MIN = 40, ABSENT_MAX = 80;
const byte ABSENT_REPEATS = 2;

const unsigned long HEAD_STEP_MS = 15;
const unsigned long HEAD_HOLD_MS = 200;

int posHead = HEAD_DEFAULT;
int headTarget = HEAD_DEFAULT;
byte headMovesLeft = 0;
unsigned long headTimer = 0;

// ===== STATES =====
const byte ARM_WAVES = 2;
const unsigned long ABSENCE_TIME = 15000UL;

enum Mode {
  MODE_NORMAL,
  MODE_UNKNOWN,
  MODE_ABSENT
};

Mode mode = MODE_NORMAL;
unsigned long lastSeenTime = 0;

// ================= PATTERNS =================

// Heart eyes
const byte heartEye[8] = {
  B00000000,
  B00000000,
  B01100110,
  B11111111,
  B11111111,
  B01111110,
  B00111100,
  B00011000
};

// Smile
const byte smile[8] = {
  B00000000,
  B00000000,
  B10000001,
  B01000010,
  B00111100,
  B00000000,
  B00000000,
  B00000000
};

// Idle eyes
const byte roundEye[8] = {
  B00000000,
  B00000000,
  B00111100,
  B01111110,
  B01111110,
  B01111110,
  B01111110,
  B00111100
};

const byte slantLeft[8] = {
  B00000000,
  B00001000,
  B00011100,
  B00111100,
  B01111110,
  B01111110,
  B01111110,
  B00111100
};

const byte slantRight[8] = {
  B00000000,
  B00010000,
  B00011000,
  B00111100,
  B01111110,
  B01111110,
  B01111110,
  B00111100
};

const byte halfEye[8] = {
  B00000000,
  B00000000,
  B00000000,
  B11111110,
  B01111100,
  B00111000,
  B00010000,
  B00000000
};

const byte droopyLeft[8] = {
  B00000000,
  B00000000,
  B00000000,
  B01000011,
  B01111111,
  B01111110,
  B00111100,
  B00000000
};

const byte droopyRight[8] = {
  B00000000,
  B00000000,
  B00000000,
  B11000010,
  B11111110,
  B01111110,
  B00111100,
  B00000000
};

const byte happyEye[8] = {
  B00000000,
  B00000000,
  B00000000,
  B00111000,
  B01000100,
  B10000010,
  B00000000,
  B00000000
};

const byte blinkEye[8] = {
  B00000000,
  B00000000,
  B00000000,
  B00000000,
  B01111110,
  B00000000,
  B00000000,
  B00000000
};

const byte surprised[8] = {
  B00000000,
  B01111110,
  B00111100,
  B00011000,
  B00011000,
  B00000000,
  B00000000,
  B00000000
};

const byte sad[8] = {
  B00000000,
  B00111100,
  B01000010,
  B10000001,
  B00000000,
  B00000000,
  B00000000,
  B00000000
};

const byte neutral[8] = {
  B00000000,
  B00000000,
  B01111110,
  B00000000,
  B00000000,
  B00000000,
  B00000000,
  B00000000
};

const byte openMouth[8] = {
  B00000000,
  B00111100,
  B01000010,
  B01000010,
  B00111100,
  B00000000,
  B00000000,
  B00000000
};