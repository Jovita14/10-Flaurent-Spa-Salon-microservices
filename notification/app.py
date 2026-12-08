import json
import os
import sqlite3
import threading
import time

import redis
from flask import Flask, jsonify, request

from obs import setup_observability

DB_PATH = os.getenv("DB_PATH", "notification.db")
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
STREAM = "reservation-events"
GROUP = "notification"
CONSUMER = os.getenv("HOSTNAME", "consumer-1")

app = Flask(__name__)
log = setup_observability(app, "notification")


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_db() as db:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id TEXT NOT NULL UNIQUE,
                type TEXT NOT NULL,
                reservation_id INTEGER NOT NULL,
                message TEXT NOT NULL,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
            """
        )


init_db()


def build_message(event):
    rid = event.get("reservation_id")
    slot = event.get("slot_start")
    kind = event.get("type")
    if kind == "reservation.created":
        return f"Reservasi #{rid} dikonfirmasi untuk {slot}."
    if kind == "reservation.completed":
        if event.get("payment_status") == "GAGAL":
            return f"Perawatan reservasi #{rid} selesai, tetapi pembayaran gagal. Mohon selesaikan pembayaran."
        return f"Perawatan reservasi #{rid} selesai dan pembayaran lunas. Terima kasih."
    if kind == "reservation.cancelled":
        return f"Reservasi #{rid} dibatalkan. Jika sudah membayar, dana dikembalikan."
    return None


def handle_event(event):
    """Simpan notifikasi. Idempoten: event_id yang sama tidak diproses dua kali."""
    message = build_message(event)
    if message is None or not event.get("event_id"):
        return False
    with get_db() as db:
        cur = db.execute(
            "INSERT OR IGNORE INTO notifications "
            "(event_id, type, reservation_id, message) VALUES (?, ?, ?, ?)",
            (event["event_id"], event["type"], event["reservation_id"], message),
        )
        inserted = cur.rowcount == 1
    if inserted:
        log.info(
            f"notifikasi terkirim (simulasi): {message}",
            extra={"trace_id": event.get("trace_id")},
        )
    return inserted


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


@app.get("/v1/notifications")
def list_notifications():
    query = "SELECT * FROM notifications"
    params = []
    reservation_id = request.args.get("reservation_id", type=int)
    if reservation_id is not None:
        query += " WHERE reservation_id = ?"
        params.append(reservation_id)
    query += " ORDER BY id"
    with get_db() as db:
        rows = db.execute(query, params).fetchall()
    return jsonify([dict(r) for r in rows])


if os.getenv("ENABLE_CONSUMER", "true") == "true":
    threading.Thread(target=consume_forever, daemon=True).start()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5004)