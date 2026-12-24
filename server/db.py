"""SQLite katmanı: şema ve yardımcı fonksiyonlar.

Tablolar:
  plates     : kayıtlı (whitelist) plakalar
  entry_log  : her giriş/çıkış/red olayı (zaman serisi; panel ve Prophet tahmini için kaynak)
Doluluk, entry_log'dan hesaplanır (giriş sayısı - çıkış sayısı), ayrı sayaç tutulmaz.
"""
import sqlite3
from contextlib import contextmanager
from datetime import datetime

from config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS plates (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    plate      TEXT NOT NULL UNIQUE,
    owner      TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS entry_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    ts         TEXT NOT NULL,              -- ISO 8601, yerel saat
    plate      TEXT,                       -- OCR çıktısı (normalize edilmiş), okunamadıysa NULL
    matched    TEXT,                       -- whitelist'teki eşleşen plaka (yoksa NULL)
    event      TEXT NOT NULL,              -- 'entry' | 'exit' | 'denied' | 'unreadable' | 'full'
    confidence REAL,                       -- OCR güveni 0-1
    occupancy  INTEGER NOT NULL            -- olay sonrası doluluk
);
CREATE INDEX IF NOT EXISTS idx_log_ts ON entry_log(ts);
"""


@contextmanager
def conn():
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    finally:
        c.close()


def init_db():
    with conn() as c:
        c.executescript(SCHEMA)


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# ---------- whitelist ----------
def add_plate(plate: str, owner: str = "") -> bool:
    with conn() as c:
        try:
            c.execute("INSERT INTO plates(plate, owner, created_at) VALUES (?,?,?)",
                      (plate, owner, now()))
            return True
        except sqlite3.IntegrityError:
            return False


def list_plates() -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute("SELECT plate, owner FROM plates ORDER BY plate")]


def remove_plate(plate: str) -> bool:
    with conn() as c:
        return c.execute("DELETE FROM plates WHERE plate=?", (plate,)).rowcount > 0


# ---------- doluluk ----------
def occupancy() -> int:
    """Son olaydaki doluluk değeri; kayıt yoksa 0."""
    with conn() as c:
        r = c.execute("SELECT occupancy FROM entry_log ORDER BY id DESC LIMIT 1").fetchone()
        return r["occupancy"] if r else 0


def inside_plates() -> set[str]:
    """Şu an içeride olan plakalar (girişi var, çıkışı yok)."""
    inside: set[str] = set()
    with conn() as c:
        for r in c.execute("SELECT matched, event FROM entry_log "
                           "WHERE event IN ('entry','exit') ORDER BY id"):
            if r["event"] == "entry":
                inside.add(r["matched"])
            else:
                inside.discard(r["matched"])
    return inside


def last_event_time(plate: str):
    with conn() as c:
        r = c.execute("SELECT ts FROM entry_log WHERE matched=? ORDER BY id DESC LIMIT 1",
                      (plate,)).fetchone()
        return datetime.fromisoformat(r["ts"]) if r else None


# ---------- log ----------
def log_event(event: str, plate, matched, confidence, occ: int) -> None:
    with conn() as c:
        c.execute("INSERT INTO entry_log(ts, plate, matched, event, confidence, occupancy) "
                  "VALUES (?,?,?,?,?,?)", (now(), plate, matched, event, confidence, occ))


def recent_logs(limit: int = 20) -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT * FROM entry_log ORDER BY id DESC LIMIT ?", (limit,))]
