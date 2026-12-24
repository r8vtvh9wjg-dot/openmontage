#!/usr/bin/env python3
"""KKTC Fırsat: kullanıcıların bildirdiği mağaza fırsatlarını toplayan küçük sunucu.

Yalnızca Python standart kütüphanesi kullanır.
    python3 server.py                      sunucuyu başlatır (http://127.0.0.1:8000)
    python3 server.py --demo               ayrı bir demo veritabanı ve örnek kayıtlarla başlatır
    python3 server.py --import dosya.csv   CSV'den toplu fırsat ekler
"""
import argparse
import csv
import datetime as dt
import hmac
import json
import math
import os
import re
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
CITIES = {
    "Lefkoşa": (35.1900, 33.3620),
    "Girne": (35.3364, 33.3182),
    "Gazimağusa": (35.1250, 33.9410),
    "Güzelyurt": (35.1980, 32.9930),
    "İskele": (35.2875, 33.8910),
    "Lefke": (35.1106, 32.8497),
}
# Kıbrıs'ın kuzeyini kaplayan kaba kutu; harita dışı hatalı konumları eler.
LAT, LNG = (34.95, 35.75), (32.55, 34.65)
CURRENCIES = ("TRY", "GBP", "EUR", "USD")
MAX_BODY = 16_384
GONE_MARGIN = 3        # "bitti" oyları "var" oylarını bu kadar geçince ilan gizlenir
DEFAULT_DAYS = 7
POSTS_PER_HOUR = 20
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS deals(
  id INTEGER PRIMARY KEY, title TEXT NOT NULL, store TEXT NOT NULL, city TEXT NOT NULL,
  lat REAL NOT NULL, lng REAL NOT NULL, exact INTEGER NOT NULL,
  old_price REAL NOT NULL, new_price REAL NOT NULL, currency TEXT NOT NULL,
  note TEXT NOT NULL, expires TEXT NOT NULL, created REAL NOT NULL, demo INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS votes(
  deal_id INTEGER NOT NULL REFERENCES deals(id) ON DELETE CASCADE,
  voter TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('var','bitti')),
  PRIMARY KEY(deal_id, voter));
"""


class Invalid(ValueError):
    """Kullanıcıya gösterilebilecek doğrulama hatası."""


def today():
    # KKTC saati (yazın +3, kışın +2) için sabit +3 yeterli: ilan en fazla 1 saat erken biter.
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=3)).date()


def _text(data, key, label, limit, required=True):
    value = data.get(key) or ""
    if not isinstance(value, str):
        raise Invalid(f"{label} metin olmalı")
    value = " ".join(value.split())
    if required and not value:
        raise Invalid(f"{label} gerekli")
    if len(value) > limit:
        raise Invalid(f"{label} en fazla {limit} karakter olabilir")
    return value


def _number(data, key, label):
    value = data.get(key)
    try:
        if isinstance(value, bool):
            raise ValueError
        value = float(value)
    except (TypeError, ValueError):
        raise Invalid(f"{label} sayı olmalı") from None
    if not math.isfinite(value):
        raise Invalid(f"{label} sayı olmalı")
    return value


def clean_deal(data):
    if not isinstance(data, dict):
        raise Invalid("Geçersiz istek")
    deal = {
        "title": _text(data, "title", "Ürün adı", 100),
        "store": _text(data, "store", "Mağaza", 80),
        "city": _text(data, "city", "Şehir", 20),
        "note": _text(data, "note", "Not", 300, required=False),
        "currency": _text(data, "currency", "Para birimi", 3, required=False) or "TRY",
        "old_price": _number(data, "old_price", "Eski fiyat"),
        "new_price": _number(data, "new_price", "Yeni fiyat"),
    }
    if deal["city"] not in CITIES:
        raise Invalid("Şehir listede yok")
    if deal["currency"] not in CURRENCIES:
        raise Invalid("Para birimi desteklenmiyor")
    if not 0 < deal["new_price"] < deal["old_price"] <= 100_000_000:
        raise Invalid("Yeni fiyat sıfırdan büyük ve eski fiyattan düşük olmalı")

    has_lat, has_lng = (data.get(k) not in (None, "") for k in ("lat", "lng"))
    if has_lat != has_lng:
        raise Invalid("Konum eksik")
    if has_lat:
        lat, lng = _number(data, "lat", "Enlem"), _number(data, "lng", "Boylam")
        if not (LAT[0] <= lat <= LAT[1] and LNG[0] <= lng <= LNG[1]):
            raise Invalid("Konum Kuzey Kıbrıs dışında")
    else:
        lat, lng = CITIES[deal["city"]]
    deal.update(lat=lat, lng=lng, exact=int(has_lat))

    raw = _text(data, "expires", "Son gün", 10, required=False)
    if raw:
        try:
            expires = dt.date.fromisoformat(raw)
        except ValueError:
            raise Invalid("Son gün YYYY-AA-GG biçiminde olmalı") from None
        if not today() <= expires <= today() + dt.timedelta(days=90):
            raise Invalid("Son gün bugün ile 90 gün sonrası arasında olmalı")
    else:
        expires = today() + dt.timedelta(days=DEFAULT_DAYS)
    deal["expires"] = expires.isoformat()
    return deal


class Store:
    def __init__(self, path):
        self.path = str(path)
        with self.connect() as db:
            db.executescript(SCHEMA)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10, factory=_Connection)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def add(self, data, demo=False):
        return self.add_many([data], demo)[0]

    def add_many(self, rows, demo=False):
        """Hepsini doğrular, sonra tek işlemde yazar: ya hepsi eklenir ya hiçbiri."""
        deals = []
        for number, row in enumerate(rows, 1):
            try:
                deals.append(clean_deal(row))
            except Invalid as error:
                raise Invalid(f"Kayıt {number}: {error}" if len(rows) > 1 else str(error)) from None
        ids = []
        with self.connect() as db:
            for deal in deals:
                deal.update(created=time.time(), demo=int(demo))
                names = ",".join(deal)
                marks = ",".join(":" + name for name in deal)
                ids.append(db.execute(f"INSERT INTO deals({names}) VALUES({marks})", deal).lastrowid)
        return ids

    def active(self):
        with self.connect() as db:
            rows = db.execute("""
              SELECT d.*, COALESCE(SUM(v.kind='var'),0) AS var_count,
                     COALESCE(SUM(v.kind='bitti'),0) AS gone_count
              FROM deals d LEFT JOIN votes v ON v.deal_id=d.id
              WHERE d.expires >= ? GROUP BY d.id
              HAVING gone_count - var_count < ? ORDER BY d.created DESC LIMIT 1000""",
                              (today().isoformat(), GONE_MARGIN)).fetchall()
        return [dict(row) for row in rows]

    def vote(self, deal_id, voter, kind):
        if kind not in ("var", "bitti"):
            raise Invalid("Geçersiz oy")
        if not isinstance(voter, str) or not re.fullmatch(r"[A-Za-z0-9-]{16,64}", voter):
            raise Invalid("Geçersiz oy kimliği")
        with self.connect() as db:
            if not db.execute("SELECT 1 FROM deals WHERE id=?", (deal_id,)).fetchone():
                return False
            db.execute("""INSERT INTO votes VALUES(?,?,?)
                          ON CONFLICT(deal_id,voter) DO UPDATE SET kind=excluded.kind""",
                       (deal_id, voter, kind))
        return True

    def delete(self, deal_id):
        with self.connect() as db:
            return db.execute("DELETE FROM deals WHERE id=?", (deal_id,)).rowcount > 0


class _Connection(sqlite3.Connection):
    """`with` bloğu bitince işlemi kapatır ve bağlantıyı da bırakır."""

    def __exit__(self, *exc):
        try:
            return super().__exit__(*exc)
        finally:
            self.close()


class Limiter:
    def __init__(self, limit, window=3600):
        self.limit, self.window, self.hits, self.lock = limit, window, {}, threading.Lock()

    def allow(self, key):
        now = time.monotonic()
        with self.lock:
            self.hits = {k: kept for k, v in self.hits.items()
                         if (kept := [t for t in v if now - t < self.window])}
            recent = self.hits.setdefault(key, [])
            if len(recent) >= self.limit:
                return False
            recent.append(now)
            return True


def make_server(store, host="127.0.0.1", port=8000, admin_token="", posts_per_hour=POSTS_PER_HOUR):
    deal_limit, vote_limit = Limiter(posts_per_hour), Limiter(posts_per_hour * 10)

    class Handler(BaseHTTPRequestHandler):
        timeout = 15

        def reply(self, status, body, kind="application/json; charset=utf-8"):
            if not isinstance(body, bytes):
                body = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; img-src 'self' data: https://tile.openstreetmap.org; "
                             "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def body(self):
            # JSON şartı, başka sitelerden form ile gönderimi de engeller.
            if self.headers.get_content_type() != "application/json":
                raise Invalid("İstek JSON olmalı")
            try:
                size = int(self.headers.get("Content-Length", ""))
                if not 0 < size <= MAX_BODY:
                    raise ValueError
                return json.loads(self.rfile.read(size))
            except (ValueError, RecursionError):
                raise Invalid("Geçersiz istek") from None

        def do_GET(self):
            path = urlsplit(self.path).path
            if path == "/api/deals":
                return self.reply(200, {"deals": store.active(), "cities": CITIES})
            file = (STATIC / (path.lstrip("/") or "index.html")).resolve()
            if file.is_relative_to(STATIC) and file.is_file() and file.suffix in TYPES:
                return self.reply(200, file.read_bytes(), TYPES[file.suffix])
            self.reply(404, {"error": "Bulunamadı"})

        def do_POST(self):
            path, ip = urlsplit(self.path).path, self.client_address[0]
            vote = re.fullmatch(r"/api/deals/(\d{1,15})/vote", path)
            try:
                if path == "/api/deals":
                    data = self.body()
                    clean_deal(data)  # hatalı form, saatlik haktan düşmesin
                    if not deal_limit.allow(ip):
                        return self.reply(429, {"error": "Çok fazla ilan. Bir saat sonra tekrar dene."})
                    return self.reply(201, {"id": store.add(data)})
                if vote:
                    data = self.body()
                    if not isinstance(data, dict):
                        raise Invalid("Geçersiz istek")
                    if not vote_limit.allow(ip):
                        return self.reply(429, {"error": "Çok fazla oy. Sonra tekrar dene."})
                    found = store.vote(int(vote[1]), data.get("voter"), data.get("kind"))
                    return self.reply(200 if found else 404, {"ok": found})
            except Invalid as error:
                return self.reply(400, {"error": str(error)})
            self.reply(404, {"error": "Bulunamadı"})

        def do_DELETE(self):
            match = re.fullmatch(r"/api/deals/(\d{1,15})", urlsplit(self.path).path)
            sent = self.headers.get("Authorization", "").encode()
            if not admin_token or not hmac.compare_digest(sent, f"Bearer {admin_token}".encode()):
                return self.reply(403, {"error": "Yetki yok"})
            found = bool(match) and store.delete(int(match[1]))
            self.reply(200 if found else 404, {"ok": found})

    return ThreadingHTTPServer((host, port), Handler)


DEMO = [
    ("Oyun monitörü 27\"", "Örnek Elektronik", "Lefkoşa", 9000, 4500, 35.1945, 33.3555),
    ("Kablosuz kulaklık", "Örnek Teknoloji", "Girne", 2400, 960, 35.3350, 33.3230),
    ("Kahve makinesi", "Örnek Ev", "Gazimağusa", 5200, 3120, 35.1310, 33.9300),
    ("Matkap seti", "Örnek Yapı Market", "Güzelyurt", 3800, 1900, None, None),
]


def main():
    parser = argparse.ArgumentParser(description="KKTC Fırsat sunucusu")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--db", type=Path)
    parser.add_argument("--demo", action="store_true", help="ayrı veritabanında örnek kayıtlar")
    parser.add_argument("--import", dest="csv", type=Path, help="CSV'den toplu ekle ve çık")
    args = parser.parse_args()
    if args.demo and args.csv:
        parser.error("--demo ve --import birlikte kullanılamaz")
    store = Store(args.db or ROOT / ("demo.db" if args.demo else "firsat.db"))

    if args.csv:
        try:
            with args.csv.open(encoding="utf-8-sig", newline="") as file:
                ids = store.add_many(list(csv.DictReader(file)))
        except (Invalid, OSError, UnicodeDecodeError, csv.Error) as error:
            parser.exit(1, f"Hiçbir kayıt eklenmedi. {error}\n")
        print(f"{len(ids)} fırsat eklendi")
        return
    if args.demo and not store.active():
        keys = ("title", "store", "city", "old_price", "new_price", "lat", "lng")
        store.add_many([dict(zip(keys, row)) for row in DEMO], demo=True)

    server = make_server(store, args.host, args.port, os.environ.get("ADMIN_TOKEN", ""))
    print(f"http://{args.host}:{server.server_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
