import os
import tempfile
import uuid

os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "test.db")
os.environ["ENABLE_CONSUMER"] = "false"

import pytest  # noqa: E402
import app as rec  # noqa: E402

client = rec.app.test_client()

CATALOG = [
    {"id": 1, "name": "Full Body Massage", "price": 350000},
    {"id": 2, "name": "Hair Spa", "price": 200000},
    {"id": 3, "name": "Facial Treatment", "price": 250000},
]


@pytest.fixture(autouse=True)
def clean_db():
    with rec.get_db() as db:
        db.execute("DELETE FROM treatment_stats")
        db.execute("DELETE FROM processed_events")


@pytest.fixture
def catalog_up(monkeypatch):
    monkeypatch.setattr(rec, "fetch_catalog", lambda *args, **kwargs: CATALOG)


def ev(kind, treatment_id):
    return {"event_id": str(uuid.uuid4()), "type": kind, "treatment_id": treatment_id}


def test_health():
    assert client.get("/health").status_code == 200


def test_ranking_by_popularity(catalog_up):
    rec.handle_event(ev("reservation.created", 2))
    rec.handle_event(ev("reservation.created", 2))
    rec.handle_event(ev("reservation.created", 1))
    data = client.get("/v1/recommendations").get_json()
    assert data["degraded"] is False
    assert data["items"][0]["treatment_id"] == 2
    assert data["items"][0]["name"] == "Hair Spa"
    assert data["items"][0]["score"] == 0.667


def test_duplicate_event_ignored(catalog_up):
    event = ev("reservation.created", 3)
    assert rec.handle_event(event) is True
    assert rec.handle_event(event) is False
    data = client.get("/v1/recommendations").get_json()
    assert data["items"][0]["reason"] == "dipesan 1 kali"


def test_cancel_decrements_but_not_below_zero(catalog_up):
    rec.handle_event(ev("reservation.created", 1))
    rec.handle_event(ev("reservation.cancelled", 1))
    rec.handle_event(ev("reservation.cancelled", 1))
    data = client.get("/v1/recommendations").get_json()
    assert all(i["reason"] == "belum ada data pemesanan" for i in data["items"])


def test_cold_start_uses_catalog(catalog_up):
    data = client.get("/v1/recommendations?limit=2").get_json()
    assert len(data["items"]) == 2
    assert data["items"][0]["reason"] == "belum ada data pemesanan"


def test_catalog_down_is_degraded(monkeypatch):
    monkeypatch.setattr(rec, "fetch_catalog", lambda *args, **kwargs: None)
    rec.handle_event(ev("reservation.created", 2))
    data = client.get("/v1/recommendations").get_json()
    assert data["degraded"] is True
    assert data["items"][0]["treatment_id"] == 2
    assert data["items"][0]["name"] is None


def test_invalid_limit():
    assert client.get("/v1/recommendations?limit=0").status_code == 400


def test_unknown_event_ignored():
    assert rec.handle_event(ev("lain.lain", 1)) is False
    assert rec.handle_event({"type": "reservation.created"}) is False