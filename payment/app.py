import os
import sqlite3

from flask import Flask, jsonify, request

from obs import setup_observability

DB_PATH = os.getenv("DB_PATH", "payment.db")

app = Flask(__name__)
log = setup_observability(app, "payment")


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_db() as db:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS payments (
                reservation_id INTEGER PRIMARY KEY,
                amount INTEGER NOT NULL,
                status TEXT NOT NULL,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
            """
        )


init_db()


def fetch(reservation_id):
    with get_db() as db:
        row = db.execute(
            "SELECT * FROM payments WHERE reservation_id = ?", (reservation_id,)
        ).fetchone()
    return dict(row) if row else None


def save(reservation_id, amount, status):
    with get_db() as db:
        db.execute(
            "INSERT INTO payments (reservation_id, amount, status) VALUES (?, ?, ?) "
            "ON CONFLICT(reservation_id) DO UPDATE SET "
            "amount = excluded.amount, status = excluded.status, "
            "updated_at = CURRENT_TIMESTAMP",
            (reservation_id, amount, status),
        )
    return fetch(reservation_id)


@app.post("/v1/payments")
def create_payment():
    data = request.get_json(silent=True) or {}
    reservation_id = data.get("reservation_id")
    amount = data.get("amount")
    simulate_fail = bool(data.get("simulate_fail", False))
    if (
        not isinstance(reservation_id, int)
        or not isinstance(amount, int)
        or amount <= 0
    ):
        return jsonify({"error": "reservation_id (int) dan amount (int > 0) wajib"}), 400

    existing = fetch(reservation_id)
    if existing and existing["status"] == "PAID":
        return jsonify(existing), 201  # idempoten: sudah lunas
    if existing and existing["status"] == "REFUNDED":
        return jsonify({"error": "pembayaran sudah di-refund"}), 409

    if simulate_fail:
        payment = save(reservation_id, amount, "FAILED")
        payment["error"] = "pembayaran gagal (simulasi)"
        return jsonify(payment), 402

    return jsonify(save(reservation_id, amount, "PAID")), 201


@app.post("/v1/payments/refund")
def refund_payment():
    data = request.get_json(silent=True) or {}
    reservation_id = data.get("reservation_id")
    if not isinstance(reservation_id, int):
        return jsonify({"error": "reservation_id (int) wajib"}), 400

    existing = fetch(reservation_id)
    if existing is None:
        return jsonify({"error": "pembayaran tidak ditemukan"}), 404
    if existing["status"] == "REFUNDED":
        return jsonify(existing), 200  # idempoten: sudah di-refund
    if existing["status"] != "PAID":
        return jsonify({"error": "tidak ada pembayaran lunas untuk di-refund"}), 409

    return jsonify(save(reservation_id, existing["amount"], "REFUNDED")), 200


@app.get("/v1/payments/<int:reservation_id>")
def get_payment(reservation_id):
    payment = fetch(reservation_id)
    if payment is None:
        return jsonify({"error": "pembayaran tidak ditemukan"}), 404
    return jsonify(payment)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5003)