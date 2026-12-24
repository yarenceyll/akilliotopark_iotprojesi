import heapq
import random
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

CAPACITY = 4
DAYS = 30
SEED = 42
DB_PATH = Path(__file__).resolve().parent / "sim.db"

WHITELIST_PLATES = [
    f"{random.Random(SEED + i).choice([6, 16, 34, 35, 54]):02d}"
    f"{''.join(random.Random(SEED + i * 7).choices('ABCDEFGHJKLMNPRSTUVYZ', k=3))}"
    f"{random.Random(SEED + i * 13).randint(10, 999)}"
    for i in range(45)
]

DENIED_PLATES = [
    "34XYZ999", "06KLM404", "35DEN123", "54YAB777",
    "16MIS505", "34ZTR808", "06GEC312", "41TAN654"
]


def get_arrival_lambda(dt: datetime, daily_noise: float) -> float:
    """Gün ve saate göre saatlik ortalama araç geliş hızı (Poisson lambda)."""
    weekday = dt.weekday()  # 0=Pazartesi ... 4=Cuma, 5=Cumartesi, 6=Pazar
    hour = dt.hour

    if hour < 7 or hour >= 22:
        base = 0.15

    elif weekday >= 5:
        if 12 <= hour <= 17:
            base = 1.4
        else:
            base = 0.7

    else:
        if 12 <= hour <= 14:      
            base = 3.2
        elif 17 <= hour <= 19:   
            base = 3.4
        elif 8 <= hour <= 11:  
            base = 1.8
        else:
            base = 1.4

        if weekday == 4 and 11 <= hour <= 14:
            base = 5.2

    return max(0.05, base * daily_noise)


def create_database(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.execute("DROP TABLE IF EXISTS entry_log")
    cur.execute("""
        CREATE TABLE entry_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            plate TEXT,
            matched INTEGER NOT NULL,
            event TEXT NOT NULL CHECK(event IN ('entry', 'exit', 'denied', 'unreadable', 'full')),
            confidence REAL NOT NULL,
            occupancy INTEGER NOT NULL CHECK(occupancy >= 0 AND occupancy <= 4)
        )
    """)
    conn.commit()
    return conn


def generate_simulation():
    rng = np.random.default_rng(SEED)
    py_rng = random.Random(SEED)

    # son 30 günü kapsayacak şekilde başlangıç ve bitiş
    end_time = datetime.now().replace(minute=0, second=0, microsecond=0)
    start_time = end_time - timedelta(days=DAYS)

    # tüm aday geliş zamanlarını oluştur
    candidate_arrivals = []
    current_hour = start_time
    daily_noise_map = {}

    while current_hour < end_time:
        day_key = current_hour.date()
        if day_key not in daily_noise_map:
            daily_noise_map[day_key] = float(rng.uniform(0.85, 1.15))

        lam = get_arrival_lambda(current_hour, daily_noise_map[day_key])
        n_arrivals = int(rng.poisson(lam))

        for _ in range(n_arrivals):
            offset_sec = py_rng.randint(0, 3599)
            arrival_ts = current_hour + timedelta(seconds=offset_sec)
            candidate_arrivals.append(arrival_ts)

        current_hour += timedelta(hours=1)

    candidate_arrivals.sort()

    # olayları kronolojik olarak işle
    scheduled_exits = []  # min-heap: (exit_ts, plate)
    inside_plates = set()
    occupancy = 0
    rows = []

    def process_exits_until(limit_ts: datetime):
        nonlocal occupancy
        while scheduled_exits and scheduled_exits[0][0] <= limit_ts:
            exit_ts, exit_plate = heapq.heappop(scheduled_exits)
            if exit_plate in inside_plates:
                inside_plates.remove(exit_plate)
                occupancy = max(0, occupancy - 1)
                rows.append((
                    exit_ts.strftime("%Y-%m-%dT%H:%M:%S"),
                    exit_plate,
                    1,
                    "exit",
                    1.0,
                    occupancy,
                ))

    for arr_ts in candidate_arrivals:
        # önce bu geliş saatinden önce çıkması gereken araçları çıkar
        process_exits_until(arr_ts)

        roll = py_rng.random()

        # %3 ihtimalle okunamayan plaka
        if roll < 0.03:
            rows.append((
                arr_ts.strftime("%Y-%m-%dT%H:%M:%S"),
                "",
                0,
                "unreadable",
                round(py_rng.uniform(0.20, 0.48), 2),
                occupancy,
            ))
            continue

        # %5 ihtimalle kayıtsız plaka (reddedildi)
        if roll < 0.08:
            plate = py_rng.choice(DENIED_PLATES)
            rows.append((
                arr_ts.strftime("%Y-%m-%dT%H:%M:%S"),
                plate,
                0,
                "denied",
                round(py_rng.uniform(0.82, 0.98), 2),
                occupancy,
            ))
            continue

        # kayıtlı araç girişi
        available_plates = [p for p in WHITELIST_PLATES if p not in inside_plates]
        if not available_plates:
            continue
        plate = py_rng.choice(available_plates)
        conf = round(py_rng.uniform(0.86, 0.99), 2)

        # kapasite doluysa 'full' olayı yazılır, doluluk değişmez
        if occupancy >= CAPACITY:
            rows.append((
                arr_ts.strftime("%Y-%m-%dT%H:%M:%S"),
                plate,
                1,
                "full",
                conf,
                occupancy,
            ))
        else:
            occupancy += 1
            inside_plates.add(plate)
            rows.append((
                arr_ts.strftime("%Y-%m-%dT%H:%M:%S"),
                plate,
                1,
                "entry",
                conf,
                occupancy,
            ))
            # 1 ile 4 saat arasında kalış süresi (Cuma öğlen biraz daha uzun)
            if arr_ts.weekday() == 4 and 11 <= arr_ts.hour <= 13:
                stay_minutes = py_rng.randint(120, 240)
            else:
                stay_minutes = py_rng.randint(60, 240)
            exit_ts = arr_ts + timedelta(minutes=stay_minutes)
            heapq.heappush(scheduled_exits, (exit_ts, plate))

    # bitiş saatine kadar olan kalan çıkışları da işle
    process_exits_until(end_time)

    # SQLite'a kaydet
    conn = create_database(DB_PATH)
    cur = conn.cursor()
    cur.executemany(
        """
        INSERT INTO entry_log (ts, plate, matched, event, confidence, occupancy)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    conn.commit()

    # doğrulama özeti yazdır
    cur.execute("SELECT COUNT(*), MIN(occupancy), MAX(occupancy) FROM entry_log")
    total, min_occ, max_occ = cur.fetchone()

    cur.execute("SELECT event, COUNT(*) FROM entry_log GROUP BY event")
    event_counts = dict(cur.fetchall())

    # cuma 14:00 ortalama doluluk kontrolü (strftime %w -> 5 = Cuma)
    cur.execute("""
        SELECT AVG(doluluk) FROM (
            SELECT strftime('%Y-%m-%d %H:00', ts) AS saat, MAX(occupancy) AS doluluk
            FROM entry_log
            WHERE event IN ('entry', 'exit')
              AND strftime('%w', ts) = '5'
              AND strftime('%H', ts) = '14'
            GROUP BY saat
        )
    """)
    fri_14_avg = cur.fetchone()[0] or 0.0
    conn.close()

    print(f"Veritabani olusturuldu: {DB_PATH}")
    print(f"Toplam kayit: {total} | Min doluluk: {min_occ} | Max doluluk: {max_occ}")
    print(f"Olay dagilimi: {event_counts}")
    print(f"Cuma 14:00 ortalama doluluk: {fri_14_avg:.2f} / {CAPACITY} (%{fri_14_avg / CAPACITY * 100:.0f})")


if __name__ == "__main__":
    generate_simulation()