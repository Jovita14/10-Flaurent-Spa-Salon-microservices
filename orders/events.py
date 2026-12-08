import json
import logging
import os
import queue
import threading
import time
import uuid

import redis

STREAM = "reservation-events"
SEND_ATTEMPTS = 3

log = logging.getLogger("orders")

_queue = queue.Queue(maxsize=1000)
_worker = None
_lock = threading.Lock()
_client = None


def _redis():
    global _client
    if _client is None:
        _client = redis.Redis.from_url(
            os.getenv("REDIS_URL", "redis://localhost:6379/0"),
            decode_responses=True,
            socket_timeout=1,
            socket_connect_timeout=1,
        )
    return _client


def _send(event):
    for attempt in range(SEND_ATTEMPTS):
        try:
            _redis().xadd(STREAM, {"data": json.dumps(event)})
            return
        except Exception as exc:  # broker mati, DNS gagal, dsb.
            if attempt == SEND_ATTEMPTS - 1:
                log.warning(
                    f"gagal mengirim event {event['type']}: {exc}",
                    extra={"trace_id": event.get("trace_id")},
                )
            else:
                time.sleep(1)


def _run():
    while True:
        event = _queue.get()
        try:
            _send(event)
        except Exception as exc:  # thread tidak boleh mati
            log.error(f"error tak terduga saat kirim event: {exc}")


def _ensure_worker():
    global _worker
    with _lock:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_run, daemon=True)
            _worker.start()


def publish(event_type, reservation, trace_id=None):
    """Antrekan event untuk dikirim di latar belakang. Tidak pernah memblokir request."""
    event = {
        "event_id": str(uuid.uuid4()),
        "type": event_type,
        "reservation_id": reservation["id"],
        "treatment_id": reservation["treatment_id"],
        "therapist_id": reservation["therapist_id"],
        "slot_start": reservation["slot_start"],
        "payment_status": reservation["payment_status"],
        "trace_id": trace_id,
    }
    try:
        _queue.put_nowait(event)
    except queue.Full:
        log.warning(
            f"antrean event penuh, event {event_type} dibuang",
            extra={"trace_id": trace_id},
        )
        return False
    _ensure_worker()
    return True