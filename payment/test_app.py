import os
import tempfile

os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "test.db")

from app import app  # noqa: E402

client = app.test_client()


def pay(rid, amount=350000, fail=False):
    return client.post(
        "/v1/payments",
        json={"reservation_id": rid, "amount": amount, "simulate_fail": fail},
    )


def refund(rid):
    return client.post("/v1/payments/refund", json={"reservation_id": rid})


def test_health():
    assert client.get("/health").status_code == 200


def test_pay_ok():
    r = pay(1)
    assert r.status_code == 201
    assert r.get_json()["status"] == "PAID"


def test_pay_is_idempotent():
    pay(2)
    r = pay(2)
    assert r.status_code == 201
    assert r.get_json()["status"] == "PAID"


def test_pay_failed():
    assert pay(3, fail=True).status_code == 402
    assert client.get("/v1/payments/3").get_json()["status"] == "FAILED"


def test_retry_after_failed():
    pay(4, fail=True)
    assert pay(4).status_code == 201


def test_invalid_input():
    assert client.post("/v1/payments", json={}).status_code == 400
    assert pay(5, amount=0).status_code == 400


def test_refund_is_idempotent():
    pay(6)
    r1 = refund(6)
    assert r1.status_code == 200
    assert r1.get_json()["status"] == "REFUNDED"
    assert refund(6).status_code == 200


def test_refund_not_found():
    assert refund(999).status_code == 404


def test_refund_failed_payment():
    pay(7, fail=True)
    assert refund(7).status_code == 409


def test_pay_after_refund_conflict():
    pay(8)
    refund(8)
    assert pay(8).status_code == 409


def test_get_not_found():
    assert client.get("/v1/payments/12345").status_code == 404