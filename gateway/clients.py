import os
import time

import requests


class ServiceUnavailable(Exception):
    pass


class CircuitBreaker:
    def __init__(self, threshold=3, reset_seconds=10):
        self.threshold = threshold
        self.reset_seconds = reset_seconds
        self.failures = 0
        self.opened_at = None

    def allow(self):
        if self.opened_at is None:
            return True
        # setelah masa tunggu, izinkan satu percobaan (half-open)
        return time.time() - self.opened_at >= self.reset_seconds

    def success(self):
        self.failures = 0
        self.opened_at = None

    def failure(self):
        self.failures += 1
        if self.failures >= self.threshold:
            self.opened_at = time.time()


breakers = {}


def call(name, method, url, trace_id=None, json=None, retries=None):
    timeout = float(os.getenv("HTTP_TIMEOUT", "2"))
    attempts = retries if retries is not None else int(os.getenv("HTTP_RETRIES", "3"))
    backoff = float(os.getenv("HTTP_BACKOFF", "0.2"))

    breaker = breakers.setdefault(name, CircuitBreaker())
    if not breaker.allow():
        raise ServiceUnavailable(f"{name}: circuit breaker terbuka")

    headers = {"X-Trace-ID": trace_id} if trace_id else {}
    last_error = "tidak diketahui"
    for attempt in range(attempts):
        try:
            resp = requests.request(
                method, url, json=json, headers=headers, timeout=timeout
            )
            if resp.status_code < 500:
                breaker.success()
                return resp
            last_error = f"status {resp.status_code}"
        except requests.RequestException as exc:
            last_error = str(exc)
        if attempt < attempts - 1:
            time.sleep(backoff * (2**attempt))

    breaker.failure()
    raise ServiceUnavailable(f"{name}: {last_error}")