import os

# Kredensial khusus tes, bukan kredensial sungguhan.
os.environ["JWT_SECRET"] = "rahasia-untuk-tes-saja-1234567890"
os.environ["GATEWAY_USER"] = "tester"
os.environ["GATEWAY_PASSWORD"] = "password-tes"

import clients  # noqa: E402
import pytest  # noqa: E402
from app import app  # noqa: E402

client = app.test_client()

RESERVATION = {"id": 1, "treatment_id": 1, "status": "DIPESAN", "payment_status": "BELUM_BAYAR"}


class Fake:
    def __init__(self, status, body=None):
        self.status_code = status
        self._body = body

    def json(self):
        return self._body


def make_fake(down=()):
    def fake_call(name, method, url, trace_id=None, json=None, retries=None):
        if name in down:
            raise clients.ServiceUnavailable(f"{name} mati")
        if name == "catalog":
            if url.endswith("/v1/treatments/1"):
                return Fake(200, {"id": 1, "name": "Full Body Massage", "price": 350000})
            if "/v1/treatments" in url:
                return Fake(200, [{"id": 1, "name": "Full Body Massage", "price": 350000}])
        if name == "orders":
            if method == "POST":
                return Fake(409, {"error": "slot tidak tersedia"})
            if url.endswith("/v1/reservations/1"):
                return Fake(200, RESERVATION)
            if url.endswith("/v1/reservations/99"):
                return Fake(404, {"error": "tidak ditemukan"})
        if name == "payment" and url.endswith("/v1/payments/1"):
            return Fake(404, {"error": "belum ada pembayaran"})
        if name == "notification":
            return Fake(200, [{"id": 1, "message": "Reservasi #1 dikonfirmasi"}])
        raise AssertionError(f"panggilan tak terduga: {name} {method} {url}")

    return fake_call


@pytest.fixture
def auth():
    r = client.post("/auth/login", json={"username": "tester", "password": "password-tes"})
    return {"Authorization": f"Bearer {r.get_json()['access_token']}"}


def test_health_is_public():
    assert client.get("/health").status_code == 200


def test_login_wrong_password():
    r = client.post("/auth/login", json={"username": "tester", "password": "salah"})
    assert r.status_code == 401


def test_login_ok_returns_token():
    r = client.post("/auth/login", json={"username": "tester", "password": "password-tes"})
    assert r.status_code == 200
    assert r.get_json()["access_token"]


def test_api_requires_token():
    assert client.get("/api/treatments").status_code == 401


def test_invalid_token_rejected():
    r = client.get("/api/treatments", headers={"Authorization": "Bearer ngawur"})
    assert r.status_code == 401


def test_forward_treatments(monkeypatch, auth):
    monkeypatch.setattr(clients, "call", make_fake())
    r = client.get("/api/treatments", headers=auth)
    assert r.status_code == 200
    assert r.get_json()[0]["name"] == "Full Body Massage"


def test_status_passthrough(monkeypatch, auth):
    monkeypatch.setattr(clients, "call", make_fake())
    body = {"treatment_id": 1, "therapist_id": 1, "slot_start": "2026-12-10T09:00:00"}
    r = client.post("/api/reservations", json=body, headers=auth)
    assert r.status_code == 409


def test_service_down_returns_503(monkeypatch, auth):
    monkeypatch.setattr(clients, "call", make_fake(down=("catalog",)))
    assert client.get("/api/treatments", headers=auth).status_code == 503


def test_internal_slot_endpoints_not_exposed(auth):
    r = client.post("/api/slots/reserve", json={}, headers=auth)
    assert r.status_code == 404


def test_summary_ok(monkeypatch, auth):
    monkeypatch.setattr(clients, "call", make_fake())
    data = client.get("/api/reservations/1/summary", headers=auth).get_json()
    assert data["reservation"]["id"] == 1
    assert data["treatment"]["name"] == "Full Body Massage"
    assert data["payment"] is None
    assert len(data["notifications"]) == 1
    assert data["partial"] is False


def test_summary_partial_when_service_down(monkeypatch, auth):
    monkeypatch.setattr(clients, "call", make_fake(down=("notification",)))
    r = client.get("/api/reservations/1/summary", headers=auth)
    assert r.status_code == 200
    data = r.get_json()
    assert data["partial"] is True
    assert data["notifications"] == []
    assert data["treatment"]["name"] == "Full Body Massage"


def test_summary_not_found(monkeypatch, auth):
    monkeypatch.setattr(clients, "call", make_fake())
    assert client.get("/api/reservations/99/summary", headers=auth).status_code == 404