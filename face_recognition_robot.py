import cv2
import face_recognition
import numpy as np
import os
import json
import shutil
import threading
import queue
import requests
import serial
import serial.tools.list_ports
import time

# ==================================================
# 1. الصوت
# ==================================================

speech_queue = queue.Queue()


def _speech_worker():
    while True:
        text = speech_queue.get()
        if text is None:
            break
        try:
            import pyttsx3
            engine = pyttsx3.init()
            for voice in engine.getProperty('voices'):
                if "zira" in voice.name.lower() or "female" in voice.name.lower():
                    engine.setProperty('voice', voice.id)
                    break
            engine.setProperty('rate', 165)
            engine.setProperty('volume', 1.0)
            engine.say(text)
            engine.runAndWait()
            engine.stop()
        except Exception as e:
            print(f"خطأ في الصوت: {e}")


threading.Thread(target=_speech_worker, daemon=True).start()


def speak(text):
    speech_queue.put(text)


# ==================================================
# 2. الأردوينو
# ==================================================

ARDUINO_PORT = "COM9"
HEARTBEAT_SECONDS = 5    # كل كم ثانية نخبر الروبوت إنه في حدا قدامه


def connect_arduino():
    try:
        ser = serial.Serial(ARDUINO_PORT, 9600, timeout=1)
        # الأردوينو بيعمل reset وقت فتح الاتصال، فبنستنى لحد ما يخلص setup
        deadline = time.time() + 8
        while time.time() < deadline:
            if b"BOOT" in ser.readline():
                print(f"تم الاتصال بالأردوينو على {ARDUINO_PORT}")
                break
        else:
            print("تحذير: المنفذ انفتح بس ما وصلت BOOT، تأكدي إنه الكود مرفوع")
        return ser
    except Exception as e:
        print(f"تعذر الاتصال على {ARDUINO_PORT}: {e}")
        return None


arduino = connect_arduino()
last_heartbeat = 0


def send_to_robot(command):
    """
    H = شخص معروف (وجه سعيد + حركة الإيدين)
    S = شخص مجهول (وجه حزين + حركة الراس)
    P = لسا في حدا قدام الكاميرا (بس عشان ما ينام)
    """
    if arduino and arduino.is_open:
        try:
            arduino.write(command.encode())
            if command != 'P':
                print(f"تم إرسال الأمر للأردوينو: {command}")
        except Exception as e:
            print(f"خطأ في إرسال الأمر: {e}")


def keep_robot_awake():
    global last_heartbeat
    if time.time() - last_heartbeat >= HEARTBEAT_SECONDS:
        send_to_robot('P')
        last_heartbeat = time.time()


def read_from_robot():
    """يقرأ ردود الأردوينو (DONE / b) بدون ما يوقف الكاميرا"""
    if not (arduino and arduino.is_open):
        return
    try:
        while arduino.in_waiting:
            reply = arduino.readline().decode(errors="ignore").strip()
            if reply == "DONE":
                print("الروبوت خلّص الحركة")
            elif reply == "b":
                print("الروبوت دخل وضع الغياب")
    except Exception as e:
        print(f"خطأ في القراءة من الأردوينو: {e}")


# ==================================================
# 3. Telegram
# ==================================================

# الأفضل تحطي التوكن كمتغير بيئة باسم BOT_TOKEN (من Run > Edit Configurations).
# وإذا بدك تحطيه هون مباشرة، الصقي التوكن الجديد بين علامتي التنصيص.
# لا تشاركي الكود وفيه التوكن.
MY_TOKEN = ""
BOT_TOKEN = (os.environ.get("BOT_TOKEN")
             or os.environ.get("TELEGRAM_BOT_TOKEN")
             or MY_TOKEN)
CHAT_ID = os.environ.get("CHAT_ID", "-1004473496073")
def _send(message):
    if not BOT_TOKEN or not CHAT_ID:
        print("[WARN] BOT_TOKEN أو CHAT_ID مش موجودين، ما انبعت إشعار.")
        return
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    try:
        response = requests.post(
            url, data={"chat_id": CHAT_ID, "text": message}, timeout=10
        )
        if response.status_code == 200:
            print(f"تم إرسال إشعار التلغرام: {message}")
        else:
            print(f"فشل إرسال التلغرام: {response.text}")
    except Exception as e:
        print(f"حدث خطأ أثناء الاتصال بالتلغرام: {e}")


def send_telegram_notification(message):
    threading.Thread(target=_send, args=(message,), daemon=True).start()


# ==================================================
# 4. الإعدادات
# ==================================================

FRAME_WIDTH = 1000
FRAME_HEIGHT = 600
TOLERANCE = 0.45
FRAMES_TO_CONFIRM = 5
UNKNOWN_FRAMES_TO_CONFIRM = 10
ABSENCE_RESET_FRAMES = 30

NUM_PHOTOS = 10          # عدد الصور لكل شخص جديد
PHOTO_INTERVAL = 0.7     # ثواني بين الصورة والتانية
INPUT_TIMEOUT = 30       # إلغاء التسجيل إذا ما صار شي

# غيّري كلمة السر (أو حطيها بمتغير البيئة ROBOT_ADMIN_PASSWORD)
ADMIN_PASSWORD = os.getenv("ROBOT_ADMIN_PASSWORD", "1234")
MAX_ATTEMPTS = 3         # عدد المحاولات الغلط المسموحة
LOCK_SECONDS = 60        # مدة القفل بعدها

WINDOW = "Robot Face Recognition"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FACES_DIR = os.path.join(BASE_DIR, "known_faces")
os.makedirs(FACES_DIR, exist_ok=True)

# الأشخاص القدامى: ينتقلون تلقائياً لمجلدات حسب الـ ID
OLD_PEOPLE = {
    "1": ("joudi", ["joudi1.jpg", "joudi2.jpg"]),
    "2": ("Farah", ["farah1.jpg", "farah2.jpg"]),
    "3": ("sondos", ["sondos1.jpg", "sondos2.jpg"]),
}

# ==================================================
# 5. قاعدة بيانات الوجوه
#    known_faces/<ID>/info.json + الصور + encodings.npy
# ==================================================

known_encodings = []
known_ids = []
names = {}   # ID -> الاسم


def save_info(person_id, name):
    with open(os.path.join(FACES_DIR, person_id, "info.json"), "w", encoding="utf-8") as f:
        json.dump({"id": person_id, "name": name}, f, ensure_ascii=False)


def migrate_old_photos():
    for person_id, (name, files) in OLD_PEOPLE.items():
        folder = os.path.join(FACES_DIR, person_id)
        existing = [f for f in files if os.path.exists(os.path.join(BASE_DIR, f))]
        if os.path.exists(folder) or not existing:
            continue
        os.makedirs(folder)
        for f in existing:
            shutil.copy(os.path.join(BASE_DIR, f), folder)
        save_info(person_id, name)


def load_database():
    for person_id in sorted(os.listdir(FACES_DIR)):
        folder = os.path.join(FACES_DIR, person_id)
        info_path = os.path.join(folder, "info.json")
        if not os.path.isfile(info_path):
            continue

        try:
            with open(info_path, encoding="utf-8") as f:
                names[person_id] = json.load(f).get("name", f"ID {person_id}")

            # ملف encodings.npy يسرّع التشغيل
            # (احذفيه إذا غيرتي صور الشخص يدوياً)
            cache = os.path.join(folder, "encodings.npy")
            if os.path.exists(cache):
                encodings = list(np.load(cache))
            else:
                encodings = []
                for filename in os.listdir(folder):
                    if filename.lower().endswith((".jpg", ".jpeg", ".png")):
                        image = face_recognition.load_image_file(
                            os.path.join(folder, filename)
                        )
                        found = face_recognition.face_encodings(image)
                        if found:
                            encodings.append(found[0])
                if encodings:
                    np.save(cache, np.array(encodings))

            known_encodings.extend(encodings)
            known_ids.extend([person_id] * len(encodings))
            print(f"ID {person_id} ({names[person_id]}): {len(encodings)} صور")
        except Exception as e:
            print(f"خطأ في تحميل ID {person_id}: {e}")


def identify(encoding):
    """ترجع (ID أو None, المسافة)"""
    if not known_encodings:
        return None, 1.0
    distances = face_recognition.face_distance(known_encodings, encoding)
    best = int(np.argmin(distances))
    if distances[best] <= TOLERANCE:
        return known_ids[best], distances[best]
    return None, distances[best]


def save_person(person_id, name, photos, encodings):
    folder = os.path.join(FACES_DIR, person_id)
    os.makedirs(folder)
    for i, photo in enumerate(photos, 1):
        # imencode + tofile يشتغل حتى لو المسار فيه أحرف عربية
        ok, buffer = cv2.imencode(".jpg", photo)
        if ok:
            buffer.tofile(os.path.join(folder, f"{i}.jpg"))
    np.save(os.path.join(folder, "encodings.npy"), np.array(encodings))
    save_info(person_id, name)

    known_encodings.extend(encodings)
    known_ids.extend([person_id] * len(encodings))
    names[person_id] = name


# ==================================================
# 6. تسجيل شخص جديد
# ==================================================

class Registration:
    """المراحل: password ثم id ثم name ثم photos"""

    failed_attempts = 0
    locked_until = 0

    def __init__(self):
        self.stage = "password"
        self.text = ""
        self.person_id = ""
        self.name = ""
        self.message = ""
        self.photos = []
        self.encodings = []
        self.last_photo = 0
        self.last_activity = time.time()
        speak("Administrator password is required.")

    def handle_key(self, key):
        """ترجع False إذا انلغى التسجيل"""
        if key == 27:                      # ESC
            return False
        if key == 255 or self.stage == "photos":
            return True

        self.last_activity = time.time()

        if key in (8, 127):                # مسح
            self.text = self.text[:-1]
        elif key in (10, 13):              # Enter
            if self.stage == "password":
                if self.text == ADMIN_PASSWORD:
                    Registration.failed_attempts = 0
                    self.stage = "id"
                    self.message = ""
                    speak("Please enter your I D.")
                else:
                    Registration.failed_attempts += 1
                    self.message = "Wrong password"
                    if Registration.failed_attempts >= MAX_ATTEMPTS:
                        Registration.failed_attempts = 0
                        Registration.locked_until = time.time() + LOCK_SECONDS
                        send_telegram_notification(
                            "Warning: wrong admin password entered several times"
                        )
                        return False
                self.text = ""
            elif self.stage == "id":
                if not self.text:
                    self.message = "ID is empty"
                elif os.path.exists(os.path.join(FACES_DIR, self.text)):
                    # منع أي شخص من إضافة وجهه على ID غيره
                    self.message = "This ID already exists"
                    self.text = ""
                else:
                    self.person_id = self.text
                    self.text = ""
                    self.message = ""
                    self.stage = "name"
            else:
                self.name = self.text.strip() or f"ID {self.person_id}"
                self.stage = "photos"
                self.last_photo = time.time() + 1   # مهلة قبل أول صورة
                speak("Look at the camera and move your head slowly.")
        else:
            char = chr(key)
            if self.stage == "password":
                if 32 <= key <= 126 and len(self.text) < 30:
                    self.text += char
            elif self.stage == "id" and char in "0123456789" and len(self.text) < 10:
                self.text += char
            elif self.stage == "name" and char.isascii() \
                    and (char.isalpha() or char == " ") and len(self.text) < 20:
                self.text += char
        return True

    def capture(self, clean_frame, rgb_small, locations):
        """ترجع True لما تكتمل الصور"""
        if time.time() - self.last_photo < PHOTO_INTERVAL:
            return False
        if len(locations) != 1:
            self.message = "Only ONE face in front of the camera"
            return False

        found = face_recognition.face_encodings(rgb_small, locations)
        if not found:
            return False
        encoding = found[0]

        if identify(encoding)[0] is not None:
            self.message = "This face is already registered"
            return False
        # التأكد أنه نفس الشخص طول التصوير
        if self.encodings and \
                face_recognition.face_distance([self.encodings[0]], encoding)[0] > 0.6:
            self.message = "Different face detected"
            return False

        self.photos.append(clean_frame)
        self.encodings.append(encoding)
        self.message = ""
        self.last_photo = self.last_activity = time.time()
        return len(self.photos) >= NUM_PHOTOS

    def draw(self, frame):
        if self.stage == "password":
            line = f"Admin password: {'*' * len(self.text)}_"
        elif self.stage == "id":
            line = f"Enter your ID: {self.text}_"
        elif self.stage == "name":
            line = f"Enter your name: {self.text}_"
        else:
            line = f"Taking photos: {len(self.photos)}/{NUM_PHOTOS}"

        cv2.rectangle(frame, (0, 0), (FRAME_WIDTH, 120), (0, 0, 0), -1)
        cv2.putText(frame, line, (20, 40), cv2.FONT_HERSHEY_SIMPLEX,
                    1, (255, 255, 255), 2)
        cv2.putText(frame, "Enter = confirm | Backspace = delete | ESC = cancel",
                    (20, 75), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (180, 180, 180), 1)
        cv2.putText(frame, self.message, (20, 105), cv2.FONT_HERSHEY_SIMPLEX,
                    0.7, (0, 165, 255), 2)


# ==================================================
# 7. البرنامج الرئيسي
# ==================================================

def main():
    print("جاري تحميل الوجوه...")
    migrate_old_photos()
    load_database()

    cap = cv2.VideoCapture(0)
    if not cap.isOpened():
        print("خطأ: لا يمكن الاتصال بالكاميرا.")
        if arduino:
            arduino.close()
        return

    print("الكاميرا تعمل! ESC للخروج.")

    logged_in = set()
    greeted = set()
    consecutive = {}
    absence = {}
    unknown_consecutive = 0
    unknown_absence = 0
    unknown_greeted = False
    registration = None

    try:
        while True:
            ret, frame = cap.read()
            if not ret:
                print("انقطع الاتصال بالكاميرا.")
                break

            frame = cv2.resize(frame, (FRAME_WIDTH, FRAME_HEIGHT))
            clean_frame = frame.copy()     # صورة بدون رسومات للحفظ
            small = cv2.resize(frame, (0, 0), fx=0.25, fy=0.25)
            rgb_small = np.ascontiguousarray(small[:, :, ::-1])
            locations = face_recognition.face_locations(rgb_small)

            # ---------- التواصل مع الروبوت ----------
            read_from_robot()
            if locations:
                keep_robot_awake()

            # ---------- وضع التسجيل ----------
            if registration:
                for top, right, bottom, left in locations:
                    cv2.rectangle(frame, (left * 4, top * 4),
                                  (right * 4, bottom * 4), (0, 165, 255), 2)

                done = False
                if registration.stage == "photos":
                    done = registration.capture(clean_frame, rgb_small, locations)

                registration.draw(frame)
                cv2.imshow(WINDOW, frame)
                key = cv2.waitKey(1) & 0xFF
                if done:
                    pid, name = registration.person_id, registration.name
                    save_person(pid, name, registration.photos,
                                registration.encodings)
                    send_to_robot('H')     # حركات الروبوت بعد التسجيل
                    speak(f"Thank you {name}. You are now registered.")
                    send_telegram_notification(
                        f"New person registered: {name} (ID {pid})"
                    )
                    greeted.add(pid)
                    logged_in.add(pid)
                    absence[pid] = 0
                    registration = None
                elif not registration.handle_key(key) or \
                        time.time() - registration.last_activity > INPUT_TIMEOUT:
                    speak("Registration cancelled.")
                    registration = None

                continue

            # ---------- وضع التعرف ----------
            seen = set()
            unknown_seen = False

            encodings = face_recognition.face_encodings(rgb_small, locations)

            for (top, right, bottom, left), encoding in zip(locations, encodings):
                person_id, distance = identify(encoding)

                if person_id:
                    seen.add(person_id)
                    label = f"{names[person_id]} | ID {person_id}"
                    color = (0, 255, 0)
                else:
                    unknown_seen = True
                    label = "Unknown"
                    color = (0, 0, 255)

                top, right, bottom, left = top * 4, right * 4, bottom * 4, left * 4
                percent = max(0, int((1 - distance) * 100))
                cv2.rectangle(frame, (left, top), (right, bottom), color, 2)
                cv2.putText(frame, f"{label} ({percent}%)", (left, top - 10),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.8, color, 2)

            # الأشخاص المعروفين
            for person_id in seen | set(consecutive):
                if person_id in seen:
                    consecutive[person_id] = consecutive.get(person_id, 0) + 1
                    absence[person_id] = 0
                    if consecutive[person_id] >= FRAMES_TO_CONFIRM \
                            and person_id not in greeted:
                        name = names[person_id]
                        send_to_robot('H')     # حركات الروبوت عند التعرف
                        speak(f"Welcome back {name}!")
                        greeted.add(person_id)
                        if person_id not in logged_in:
                            send_telegram_notification(
                                f"Eng. {name} logged in successfully"
                            )
                            logged_in.add(person_id)
                else:
                    consecutive[person_id] = 0
                    absence[person_id] = absence.get(person_id, 0) + 1
                    if absence[person_id] >= ABSENCE_RESET_FRAMES:
                        greeted.discard(person_id)

            # الشخص المجهول (العداد يزيد مرة وحدة بكل فريم)
            start_registration = False
            if unknown_seen:
                unknown_consecutive += 1
                unknown_absence = 0
                if unknown_consecutive >= UNKNOWN_FRAMES_TO_CONFIRM \
                        and not unknown_greeted and len(locations) == 1:
                    send_to_robot('S')     # وجه حزين + حركة الراس
                    speak("Sorry, I do not recognize you.")
                    unknown_greeted = True
                    start_registration = True
            else:
                unknown_consecutive = 0
                unknown_absence += 1
                if unknown_absence >= ABSENCE_RESET_FRAMES:
                    unknown_greeted = False

            cv2.imshow(WINDOW, frame)
            key = cv2.waitKey(1) & 0xFF
            if key == 27:
                break
# R لإعادة فتح التسجيل يدوياً
            wants_registration = start_registration or \
                (key in (ord('r'), ord('R')) and unknown_seen)
            if wants_registration and time.time() >= Registration.locked_until:
                registration = Registration()

    finally:
        cap.release()
        cv2.destroyAllWindows()
        if arduino and arduino.is_open:
            arduino.close()
        speech_queue.put(None)
        print("تم إيقاف البرنامج وإغلاق الاتصالات.")


if __name__ == "__main__":
    main()
