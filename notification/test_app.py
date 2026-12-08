import os
import tempfile
import uuid

os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "test.db")
os.environ["ENABLE_CONSUMER"] = "false"

from app import app, handle_event  # noqa: E402

client = app.test_client()


def make_event(kind="reservation.created", rid=1, **extra):
    event = {
        "event_id": str(uuid.uuid4()),
        "type": kind,
        "reservation_id": rid,
        "slot_start": "2026-12-10T09:00:00",
        "trace_id": "t-1",
    }
    event.update(extra)
    return event


def test_health():
    assert client.get("/health").status_code == 200


def test_created_is_stored():
    assert handle_event(make_event(rid=10)) is True
    data = client.get("/v1/notifications?reservation_id=10").get_json()
    assert len(data) == 1
    assert "dikonfirmasi" in data[0]["message"]


def test_duplicate_event_ignored():
    event = make_event(rid=11)
    assert handle_event(event) is True
    assert handle_event(event) is False
    assert len(client.get("/v1/notifications?reservation_id=11").get_json()) == 1


def test_payment_failed_message():
    handle_event(make_event("reservation.completed", rid=12, payment_status="GAGAL"))
    msg = client.get("/v1/notifications?reservation_id=12").get_json()[0]["message"]
    assert "gagal" in msg


def test_unknown_type_ignored():
    assert handle_event(make_event("lain.lain", rid=13)) is False
    assert client.get("/v1/notifications?reservation_id=13").get_json() == []


def test_filter_by_reservation():
    handle_event(make_event(rid=14))
    handle_event(make_event("reservation.cancelled", rid=15))
    data = client.get("/v1/notifications?reservation_id=15").get_json()
    assert len(data) == 1
    assert data[0]["type"] == "reservation.cancelled"