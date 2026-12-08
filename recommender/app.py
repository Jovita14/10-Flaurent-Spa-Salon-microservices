import json
import os
import sqlite3
import threading
import time

import redis
import requests
from flask import Flask, g, jsonify, request

from obs import setup_observability

DB_PATH = os.getenv("DB_PATH", "recommender.db")
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
CATALOG_URL = os.getenv("CATALOG_URL", "http://localhost:5001")
STREAM = "reservation-events"
GROUP = "recommender"
CONSUMER = os.getenv("HOSTNAME", "consumer-1")

app = Flask(__name__)
log = setup_observability(app, "recommender")


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_db() as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS treatment_stats (
                treatment_id INTEGER PRIMARY KEY,
                bookings INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS processed_events (
                event_id TEXT PRIMARY KEY
            );
            """
        )


init_db()


def handle_event(event):
    """Perbarui statistik popularitas. Idempoten: event_id yang sama diabaikan."""
    kind = event.get("type")
    treatment_id = event.get("treatment_id")
    event_id = event.get("event_id")
    if (
        kind not in ("reservation.created", "reservation.cancelled")
        or not event_id
        or not isinstance(treatment_id, int)
    ):
        return False

    delta = 1 if kind == "reservation.created" else -1
    with get_db() as db:
        cur = db.execute(
            "INSERT OR IGNORE INTO processed_events (event_id) VALUES (?)", (event_id,)
        )
        if cur.rowcount != 1:
            return False
        db.execute(
            "INSERT INTO treatment_stats (treatment_id, bookings) VALUES (?, MAX(?, 0)) "
            "ON CONFLICT(treatment_id) DO UPDATE SET bookings = MAX(bookings + ?, 0)",
            (treatment_id, delta, delta),
        )
    return True


def consume_forever():
    r = None
    while True:
        try:
            if r is None:
                r = redis.Redis.from_url(
                    REDIS_URL, decode_responses=True, socket_timeout=15
                )
                try:
                    r.xgroup_create(STREAM, GROUP, id="0", mkstream=True)
                except redis.ResponseError:
                    pass  # grup sudah ada
            resp = r.xreadgroup(GROUP, CONSUMER, {STREAM: ">"}, count=10, block=5000)
            for _stream, messages in resp or []:
                for msg_id, fields in messages:
                    try:
                        handle_event(json.loads(fields["data"]))
                    except (ValueError, KeyError):
                        log.error("event rusak, dilewati")
                    r.xack(STREAM, GROUP, msg_id)
        except Exception as exc:  # broker mati, jaringan putus, dsb.
            log.warning(f"consumer terganggu, mencoba lagi: {exc}")
            r = None
            time.sleep(2)


def fetch_catalog(trace_id=None):
    """Ambil daftar treatment dari catalog. Mengembalikan None kalau gagal."""
    headers = {"X-Trace-ID": trace_id} if trace_id else {}
    try:
        resp = requests.get(f"{CATALOG_URL}/v1/treatments", headers=headers, timeout=2)
        if resp.status_code == 200:
            return resp.json()
    except requests.RequestException:
        pass
    return None


@app.get("/v1/recommendations")
def recommendations():
    limit = request.args.get("limit", default=3, type=int)
    if limit < 1 or limit > 20:
        return jsonify({"error": "limit harus antara 1 dan 20"}), 400

    with get_db() as db:
        stats = [
            dict(r)
            for r in db.execute(
                "SELECT treatment_id, bookings FROM treatment_stats "
                "WHERE bookings > 0 ORDER BY bookings DESC, treatment_id LIMIT ?",
                (limit,),
            ).fetchall()
        ]
        total = db.execute(
            "SELECT COALESCE(SUM(bookings), 0) FROM treatment_stats"
        ).fetchone()[0]

    catalog = fetch_catalog(g.trace_id)
    by_id = {t["id"]: t for t in catalog} if catalog else {}

    if stats:
        items = []
        for s in stats:
            t = by_id.get(s["treatment_id"], {})
            items.append(
                {
                    "treatment_id": s["treatment_id"],
                    "name": t.get("name"),
                    "price": t.get("price"),
                    "score": round(s["bookings"] / total, 3),
                    "reason": f"dipesan {s['bookings']} kali",
                }
            )
    else:
        items = [
            {
                "treatment_id": t["id"],
                "name": t["name"],
                "price": t["price"],
                "score": 0.0,
                "reason": "belum ada data pemesanan",
            }
            for t in (catalog or [])[:limit]
        ]

    return jsonify({"items": items, "degraded": catalog is None})


if os.getenv("ENABLE_CONSUMER", "true") == "true":
    threading.Thread(target=consume_forever, daemon=True).start()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5005)