import os
import tempfile

os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "test.db")

from app import app  # noqa: E402

client = app.test_client()


def test_health():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.get_json()["status"] == "ok"
    assert "X-Trace-ID" in r.headers


def test_list_treatments():
    r = client.get("/v1/treatments")
    assert r.status_code == 200
    assert len(r.get_json()) >= 1


def test_treatment_not_found():
    assert client.get("/v1/treatments/999").status_code == 404


def test_reserve_and_release_flow():
    body = {"therapist_id": 1, "slot_start": "2026-12-10T09:00:00"}
    assert client.post("/v1/slots/reserve", json=body).status_code == 200
    assert client.post("/v1/slots/reserve", json=body).status_code == 409
    assert client.post("/v1/slots/release", json=body).status_code == 200
    assert client.post("/v1/slots/reserve", json=body).status_code == 200


def test_reserve_invalid_input():
    assert client.post("/v1/slots/reserve", json={}).status_code == 400
    body = {"therapist_id": 1, "slot_start": "2000-01-01T00:00:00"}
    assert client.post("/v1/slots/reserve", json=body).status_code == 404