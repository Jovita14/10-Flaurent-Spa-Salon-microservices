import os
import sqlite3

from flask import Flask, jsonify, request

from obs import setup_observability

DB_PATH = os.getenv("DB_PATH", "catalog.db")

app = Flask(__name__)
log = setup_observability(app, "catalog")


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_db() as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS treatments (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                duration_min INTEGER NOT NULL,
                price INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS therapists (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS slots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                therapist_id INTEGER NOT NULL,
                slot_start TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'AVAILABLE',
                UNIQUE (therapist_id, slot_start)
            );
            """
        )
        if db.execute("SELECT COUNT(*) FROM treatments").fetchone()[0] == 0:
            db.executemany(
                "INSERT INTO treatments VALUES (?, ?, ?, ?)",
                [
                    (1, "Full Body Massage", 60, 350000),
                    (2, "Hair Spa", 45, 200000),
                    (3, "Facial Treatment", 50, 250000),
                ],
            )
            db.executemany(
                "INSERT INTO therapists VALUES (?, ?)",
                [(1, "Therapist A"), (2, "Therapist B")],
            )
            for therapist_id in (1, 2):
                for day in ("2026-12-10", "2026-12-11", "2026-12-12"):
                    for hour in ("09", "11", "13"):
                        db.execute(
                            "INSERT INTO slots (therapist_id, slot_start) VALUES (?, ?)",
                            (therapist_id, f"{day}T{hour}:00:00"),
                        )


init_db()


def parse_slot_body():
    data = request.get_json(silent=True) or {}
    therapist_id = data.get("therapist_id")
    slot_start = data.get("slot_start")
    if not isinstance(therapist_id, int) or not isinstance(slot_start, str):
        return None, None
    return therapist_id, slot_start


@app.get("/v1/treatments")
def list_treatments():
    with get_db() as db:
        rows = db.execute("SELECT * FROM treatments").fetchall()
    return jsonify([dict(r) for r in rows])


@app.get("/v1/treatments/<int:treatment_id>")
def get_treatment(treatment_id):
    with get_db() as db:
        row = db.execute(
            "SELECT * FROM treatments WHERE id = ?", (treatment_id,)
        ).fetchone()
    if row is None:
        return jsonify({"error": "treatment tidak ditemukan"}), 404
    return jsonify(dict(row))


@app.get("/v1/therapists")
def list_therapists():
    with get_db() as db:
        rows = db.execute("SELECT * FROM therapists").fetchall()
    return jsonify([dict(r) for r in rows])


@app.get("/v1/slots")
def list_slots():
    query = "SELECT * FROM slots WHERE 1=1"
    params = []
    therapist_id = request.args.get("therapist_id", type=int)
    if therapist_id is not None:
        query += " AND therapist_id = ?"
        params.append(therapist_id)
    if request.args.get("available") == "true":
        query += " AND status = 'AVAILABLE'"
    query += " ORDER BY slot_start"
    with get_db() as db:
        rows = db.execute(query, params).fetchall()
    return jsonify([dict(r) for r in rows])


@app.post("/v1/slots/reserve")
def reserve_slot():
    therapist_id, slot_start = parse_slot_body()
    if therapist_id is None:
        return jsonify({"error": "therapist_id (int) dan slot_start (string) wajib"}), 400
    with get_db() as db:
        cur = db.execute(
            "UPDATE slots SET status = 'BOOKED' "
            "WHERE therapist_id = ? AND slot_start = ? AND status = 'AVAILABLE'",
            (therapist_id, slot_start),
        )
        if cur.rowcount == 1:
            return jsonify({"status": "BOOKED"}), 200
        exists = db.execute(
            "SELECT 1 FROM slots WHERE therapist_id = ? AND slot_start = ?",
            (therapist_id, slot_start),
        ).fetchone()
    if exists is None:
        return jsonify({"error": "slot tidak ditemukan"}), 404
    return jsonify({"error": "slot tidak tersedia"}), 409


@app.post("/v1/slots/release")
def release_slot():
    therapist_id, slot_start = parse_slot_body()
    if therapist_id is None:
        return jsonify({"error": "therapist_id (int) dan slot_start (string) wajib"}), 400
    with get_db() as db:
        cur = db.execute(
            "UPDATE slots SET status = 'AVAILABLE' "
            "WHERE therapist_id = ? AND slot_start = ?",
            (therapist_id, slot_start),
        )
        if cur.rowcount == 0:
            return jsonify({"error": "slot tidak ditemukan"}), 404
    return jsonify({"status": "AVAILABLE"}), 200


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5001)