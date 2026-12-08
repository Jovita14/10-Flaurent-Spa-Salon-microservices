import json
import os
import uuid

import redis

STREAM = "reservation-events"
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


def publish(event_type, reservation, trace_id=None):
    """Kirim event ke broker. Gagal kirim tidak boleh menggagalkan request."""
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
        _redis().xadd(STREAM, {"data": json.dumps(event)})
        return True
    except redis.RedisError:
        return False