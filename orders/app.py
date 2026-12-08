import os
import sqlite3

from flask import Flask, g, jsonify, request

import clients
import events
from obs import setup_observability

DB_PATH = os.getenv("DB_PATH", "orders.db")
CATALOG_URL = os.getenv("CATALOG_URL", "http://localhost:5001")
PAYMENT_URL = os.getenv("PAYMENT_URL", "http://localhost:5003")

app = Flask(__name__)
log = setup_observability(app, "orders")


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_db() as db:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS reservations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                treatment_id INTEGER NOT NULL,
                therapist_id INTEGER NOT NULL,
                slot_start TEXT NOT NULL,
                amount INTEGER NOT NULL,
                status TEXT NOT NULL,
                payment_status TEXT NOT NULL,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
            """
        )


init_db()


def fetch(rid):
    with get_db() as db:
        row = db.execute("SELECT * FROM reservations WHERE id = ?", (rid,)).fetchone()
    return dict(row) if row else None


def update(rid, status, payment_status):
    with get_db() as db:
        db.execute(
            "UPDATE reservations SET status = ?, payment_status = ? WHERE id = ?",
            (status, payment_status, rid),
        )
    return fetch(rid)


def unavailable(exc):
    log.warning(f"layanan tidak tersedia: {exc}", extra={"trace_id": g.trace_id})
    return jsonify({"error": f"layanan lain tidak tersedia ({exc})"}), 503


def slot_body(row):
    return {"therapist_id": row["therapist_id"], "slot_start": row["slot_start"]}


@app.post("/v1/reservations")
def create_reservation():
    data = request.get_json(silent=True) or {}
    treatment_id = data.get("treatment_id")
    therapist_id = data.get("therapist_id")
    slot_start = data.get("slot_start")
    if not (
        isinstance(treatment_id, int)
        and isinstance(therapist_id, int)
        and isinstance(slot_start, str)
    ):
        return jsonify({"error": "treatment_id, therapist_id (int) dan slot_start (string) wajib"}), 400

    slot = {"therapist_id": therapist_id, "slot_start": slot_start}
    try:
        t = clients.call(
            "catalog", "GET", f"{CATALOG_URL}/v1/treatments/{treatment_id}", g.trace_id
        )
        if t.status_code == 404:
            return jsonify({"error": "treatment tidak valid"}), 400
        if t.status_code != 200:
            return jsonify({"error": "gagal membaca katalog"}), 502
        price = t.json()["price"]

        r = clients.call(
            "catalog", "POST", f"{CATALOG_URL}/v1/slots/reserve", g.trace_id, json=slot
        )
    except clients.ServiceUnavailable as exc:
        return unavailable(exc)

    if r.status_code == 409:
        return jsonify({"error": "slot tidak tersedia"}), 409
    if r.status_code == 404:
        return jsonify({"error": "slot tidak ditemukan"}), 400
    if r.status_code != 200:
        return jsonify({"error": "gagal mengunci slot"}), 502

    # slot sudah terkunci; kalau penyimpanan gagal, lepas lagi (kompensasi)
    try:
        with get_db() as db:
            cur = db.execute(
                "INSERT INTO reservations "
                "(treatment_id, therapist_id, slot_start, amount, status, payment_status) "
                "VALUES (?, ?, ?, ?, 'DIPESAN', 'BELUM_BAYAR')",
                (treatment_id, therapist_id, slot_start, price),
            )
            rid = cur.lastrowid
    except sqlite3.Error:
        try:
            clients.call(
                "catalog", "POST", f"{CATALOG_URL}/v1/slots/release", g.trace_id, json=slot
            )
        except clients.ServiceUnavailable:
            pass
        return jsonify({"error": "gagal menyimpan reservasi"}), 500

    row = fetch(rid)
    events.publish("reservation.created", row, g.trace_id)
    return jsonify(row), 201


@app.get("/v1/reservations/<int:rid>")
def get_reservation(rid):
    row = fetch(rid)
    if row is None:
        return jsonify({"error": "reservasi tidak ditemukan"}), 404
    return jsonify(row)


@app.post("/v1/reservations/<int:rid>/complete")
def complete_reservation(rid):
    row = fetch(rid)
    if row is None:
        return jsonify({"error": "reservasi tidak ditemukan"}), 404
    if row["status"] != "DIPESAN":
        return jsonify({"error": "reservasi tidak berstatus DIPESAN"}), 409

    data = request.get_json(silent=True) or {}
    payload = {
        "reservation_id": rid,
        "amount": row["amount"],
        "simulate_fail": bool(data.get("simulate_payment_fail", False)),
    }
    try:
        resp = clients.call(
            "payment", "POST", f"{PAYMENT_URL}/v1/payments", g.trace_id, json=payload
        )
    except clients.ServiceUnavailable as exc:
        return unavailable(exc)

    if resp.status_code == 201:
        body = update(rid, "SELESAI", "LUNAS")
        events.publish("reservation.completed", body, g.trace_id)
        return jsonify(body), 200
    if resp.status_code == 402:
        body = update(rid, "SELESAI", "GAGAL")
        events.publish("reservation.completed", body, g.trace_id)
        body["error"] = "pembayaran gagal, reservasi selesai tetapi belum lunas"
        return jsonify(body), 402
    return jsonify({"error": "gagal memproses pembayaran"}), 502


@app.post("/v1/reservations/<int:rid>/cancel")
def cancel_reservation(rid):
    row = fetch(rid)
    if row is None:
        return jsonify({"error": "reservasi tidak ditemukan"}), 404
    if row["status"] == "DIBATALKAN":
        return jsonify(row), 200  # aman dipanggil berulang

    refunded = row["payment_status"] == "LUNAS"
    try:
        if refunded:
            rf = clients.call(
                "payment", "POST", f"{PAYMENT_URL}/v1/payments/refund",
                g.trace_id, json={"reservation_id": rid},
            )
            if rf.status_code != 200:
                return jsonify({"error": "refund gagal"}), 502
        rel = clients.call(
            "catalog", "POST", f"{CATALOG_URL}/v1/slots/release",
            g.trace_id, json=slot_body(row),
        )
        if rel.status_code != 200:
            return jsonify({"error": "gagal melepas slot"}), 502
    except clients.ServiceUnavailable as exc:
        return unavailable(exc)

    new_payment = "DIKEMBALIKAN" if refunded else row["payment_status"]
    body = update(rid, "DIBATALKAN", new_payment)
    events.publish("reservation.cancelled", body, g.trace_id)
    return jsonify(body), 200


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5002)