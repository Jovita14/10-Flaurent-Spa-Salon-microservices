import os
import tempfile

os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "test.db")

import clients  # noqa: E402
import events  # noqa: E402
import pytest  # noqa: E402
from app import app  # noqa: E402

client = app.test_client()
BODY = {"treatment_id": 1, "therapist_id": 1, "slot_start": "2026-12-10T09:00:00"}


@pytest.fixture(autouse=True)
def no_broker(monkeypatch):
    monkeypatch.setattr(events, "publish", lambda *args, **kwargs: True)


class Fake:
    def __init__(self, status, body=None):
        self.status_code = status
        self._body = body or {}

    def json(self):
        return self._body


def make_fake(slot=200, payment=201, refund=200):
    def fake_call(name, method, url, trace_id=None, json=None):
        if url.endswith("/v1/slots/reserve"):
            return Fake(slot)
        if url.endswith("/v1/slots/release"):
            return Fake(200)
        if "/v1/treatments/" in url:
            if url.endswith("/999"):
                return Fake(404)
            return Fake(200, {"id": 1, "price": 350000})
        if url.endswith("/v1/payments/refund"):
            return Fake(refund)
        if url.endswith("/v1/payments"):
            return Fake(payment)
        raise AssertionError(f"url tak terduga: {url}")

    return fake_call


def create(monkeypatch, **kwargs):
    monkeypatch.setattr(clients, "call", make_fake(**kwargs))
    return client.post("/v1/reservations", json=BODY)


def test_health():
    assert client.get("/health").status_code == 200


def test_create_ok(monkeypatch):
    r = create(monkeypatch)
    assert r.status_code == 201
    data = r.get_json()
    assert data["status"] == "DIPESAN"
    assert data["amount"] == 350000


def test_create_slot_unavailable(monkeypatch):
    assert create(monkeypatch, slot=409).status_code == 409


def test_create_invalid_input(monkeypatch):
    monkeypatch.setattr(clients, "call", make_fake())
    assert client.post("/v1/reservations", json={}).status_code == 400


def test_create_unknown_treatment(monkeypatch):
    monkeypatch.setattr(clients, "call", make_fake())
    body = dict(BODY, treatment_id=999)
    assert client.post("/v1/reservations", json=body).status_code == 400


def test_create_catalog_down(monkeypatch):
    def down(*args, **kwargs):
        raise clients.ServiceUnavailable("catalog mati")

    monkeypatch.setattr(clients, "call", down)
    assert client.post("/v1/reservations", json=BODY).status_code == 503


def test_get_not_found():
    assert client.get("/v1/reservations/99999").status_code == 404


def test_complete_paid(monkeypatch):
    rid = create(monkeypatch).get_json()["id"]
    r = client.post(f"/v1/reservations/{rid}/complete", json={})
    assert r.status_code == 200
    assert r.get_json()["payment_status"] == "LUNAS"
    assert client.post(f"/v1/reservations/{rid}/complete", json={}).status_code == 409


def test_complete_payment_failed(monkeypatch):
    rid = create(monkeypatch, payment=402).get_json()["id"]
    r = client.post(f"/v1/reservations/{rid}/complete", json={})
    assert r.status_code == 402
    data = client.get(f"/v1/reservations/{rid}").get_json()
    assert data["status"] == "SELESAI"
    assert data["payment_status"] == "GAGAL"


def test_cancel_with_refund_is_idempotent(monkeypatch):
    rid = create(monkeypatch).get_json()["id"]
    client.post(f"/v1/reservations/{rid}/complete", json={})
    r = client.post(f"/v1/reservations/{rid}/cancel")
    assert r.status_code == 200
    assert r.get_json()["status"] == "DIBATALKAN"
    assert r.get_json()["payment_status"] == "DIKEMBALIKAN"
    assert client.post(f"/v1/reservations/{rid}/cancel").status_code == 200


def test_cancel_unpaid_releases_slot(monkeypatch):
    rid = create(monkeypatch).get_json()["id"]
    r = client.post(f"/v1/reservations/{rid}/cancel")
    assert r.status_code == 200
    assert r.get_json()["payment_status"] == "BELUM_BAYAR"