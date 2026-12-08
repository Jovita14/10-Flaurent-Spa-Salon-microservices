import hmac
import os
from datetime import datetime, timedelta, timezone

import jwt
from flask import Flask, g, jsonify, request

import clients
from obs import setup_observability

# Kredensial dibaca dari environment (.env), tidak ada nilai bawaan di kode.
JWT_SECRET = os.environ.get("JWT_SECRET")
GATEWAY_USER = os.environ.get("GATEWAY_USER")
GATEWAY_PASSWORD = os.environ.get("GATEWAY_PASSWORD")
missing = [
    name
    for name, value in (
        ("JWT_SECRET", JWT_SECRET),
        ("GATEWAY_USER", GATEWAY_USER),
        ("GATEWAY_PASSWORD", GATEWAY_PASSWORD),
    )
    if not value
]
if missing:
    raise RuntimeError(f"Environment belum diatur: {', '.join(missing)} (lihat .env.example)")

CATALOG_URL = os.getenv("CATALOG_URL", "http://localhost:5001")
ORDERS_URL = os.getenv("ORDERS_URL", "http://localhost:5002")
PAYMENT_URL = os.getenv("PAYMENT_URL", "http://localhost:5003")
NOTIFICATION_URL = os.getenv("NOTIFICATION_URL", "http://localhost:5004")
RECOMMENDER_URL = os.getenv("RECOMMENDER_URL", "http://localhost:5005")
TOKEN_TTL_MINUTES = int(os.getenv("TOKEN_TTL_MINUTES", "60"))

PUBLIC_PATHS = {"/health", "/metrics", "/auth/login"}

app = Flask(__name__)
log = setup_observability(app, "gateway")


@app.before_request
def require_token():
    if request.path in PUBLIC_PATHS:
        return None
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        return jsonify({"error": "token diperlukan"}), 401
    try:
        jwt.decode(header[7:], JWT_SECRET, algorithms=["HS256"])
    except jwt.PyJWTError:
        return jsonify({"error": "token tidak valid atau kedaluwarsa"}), 401
    return None


@app.post("/auth/login")
def login():
    data = request.get_json(silent=True) or {}
    username = str(data.get("username", ""))
    password = str(data.get("password", ""))
    ok_user = hmac.compare_digest(username, GATEWAY_USER)
    ok_pass = hmac.compare_digest(password, GATEWAY_PASSWORD)
    if not (ok_user and ok_pass):
        return jsonify({"error": "username atau password salah"}), 401
    exp = datetime.now(timezone.utc) + timedelta(minutes=TOKEN_TTL_MINUTES)
    token = jwt.encode({"sub": username, "exp": exp}, JWT_SECRET, algorithm="HS256")
    return jsonify({"access_token": token, "token_type": "Bearer"})


def forward(name, method, url):
    """Teruskan request ke layanan lain, lengkap dengan trace ID dan query string."""
    if request.query_string:
        url = f"{url}?{request.query_string.decode()}"
    body = None
    retries = None
    if method != "GET":
        body = request.get_json(silent=True) or {}
        retries = 1  # jangan mengulang aksi yang mengubah data
    try:
        resp = clients.call(name, method, url, g.trace_id, json=body, retries=retries)
    except clients.ServiceUnavailable as exc:
        return jsonify({"error": f"layanan {name} tidak tersedia", "detail": str(exc)}), 503
    try:
        return jsonify(resp.json()), resp.status_code
    except ValueError:
        return jsonify({"error": f"respons layanan {name} tidak valid"}), 502


@app.get("/api/treatments")
def api_treatments():
    return forward("catalog", "GET", f"{CATALOG_URL}/v1/treatments")


@app.get("/api/treatments/<int:tid>")
def api_treatment(tid):
    return forward("catalog", "GET", f"{CATALOG_URL}/v1/treatments/{tid}")


@app.get("/api/therapists")
def api_therapists():
    return forward("catalog", "GET", f"{CATALOG_URL}/v1/therapists")


@app.get("/api/slots")
def api_slots():
    return forward("catalog", "GET", f"{CATALOG_URL}/v1/slots")


@app.post("/api/reservations")
def api_create_reservation():
    return forward("orders", "POST", f"{ORDERS_URL}/v1/reservations")


@app.get("/api/reservations/<int:rid>")
def api_get_reservation(rid):
    return forward("orders", "GET", f"{ORDERS_URL}/v1/reservations/{rid}")


@app.post("/api/reservations/<int:rid>/complete")
def api_complete_reservation(rid):
    return forward("orders", "POST", f"{ORDERS_URL}/v1/reservations/{rid}/complete")


@app.post("/api/reservations/<int:rid>/cancel")
def api_cancel_reservation(rid):
    return forward("orders", "POST", f"{ORDERS_URL}/v1/reservations/{rid}/cancel")


@app.get("/api/notifications")
def api_notifications():
    return forward("notification", "GET", f"{NOTIFICATION_URL}/v1/notifications")


@app.get("/api/recommendations")
def api_recommendations():
    return forward("recommender", "GET", f"{RECOMMENDER_URL}/v1/recommendations")


def optional_get(name, url):
    """Kembalikan (data, ok). 404 dianggap data kosong yang sah; gangguan layanan membuat ok=False."""
    try:
        resp = clients.call(name, "GET", url, g.trace_id)
    except clients.ServiceUnavailable:
        return None, False
    if resp.status_code == 200:
        return resp.json(), True
    if resp.status_code == 404:
        return None, True
    return None, False


@app.get("/api/reservations/<int:rid>/summary")
def reservation_summary(rid):
    """Endpoint komposit: reservasi + treatment + pembayaran + notifikasi."""
    try:
        r = clients.call("orders", "GET", f"{ORDERS_URL}/v1/reservations/{rid}", g.trace_id)
    except clients.ServiceUnavailable as exc:
        return jsonify({"error": "layanan orders tidak tersedia", "detail": str(exc)}), 503
    if r.status_code == 404:
        return jsonify({"error": "reservasi tidak ditemukan"}), 404
    if r.status_code != 200:
        return jsonify({"error": "gagal membaca reservasi"}), 502
    reservation = r.json()

    treatment, ok_t = optional_get(
        "catalog", f"{CATALOG_URL}/v1/treatments/{reservation['treatment_id']}"
    )
    payment, ok_p = optional_get("payment", f"{PAYMENT_URL}/v1/payments/{rid}")
    notifications, ok_n = optional_get(
        "notification", f"{NOTIFICATION_URL}/v1/notifications?reservation_id={rid}"
    )
    return jsonify(
        {
            "reservation": reservation,
            "treatment": treatment,
            "payment": payment,
            "notifications": notifications or [],
            "partial": not (ok_t and ok_p and ok_n),
        }
    )


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000)