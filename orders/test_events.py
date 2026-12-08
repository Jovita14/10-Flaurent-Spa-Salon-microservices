import queue

import events

RESERVATION = {
    "id": 1,
    "treatment_id": 1,
    "therapist_id": 1,
    "slot_start": "2026-12-10T09:00:00",
    "payment_status": "BELUM_BAYAR",
}


def test_publish_only_enqueues(monkeypatch):
    monkeypatch.setattr(events, "_ensure_worker", lambda: None)
    monkeypatch.setattr(events, "_queue", queue.Queue(maxsize=10))
    assert events.publish("reservation.created", RESERVATION, "t-1") is True
    event = events._queue.get_nowait()
    assert event["type"] == "reservation.created"
    assert event["trace_id"] == "t-1"


def test_publish_drops_when_queue_full(monkeypatch):
    monkeypatch.setattr(events, "_ensure_worker", lambda: None)
    monkeypatch.setattr(events, "_queue", queue.Queue(maxsize=1))
    assert events.publish("reservation.created", RESERVATION) is True
    assert events.publish("reservation.created", RESERVATION) is False