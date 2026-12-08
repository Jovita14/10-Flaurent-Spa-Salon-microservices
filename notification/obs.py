import json
import logging
import time
import uuid

from flask import g, request


class JsonFormatter(logging.Formatter):
    def __init__(self, service):
        super().__init__()
        self.service = service

    def format(self, record):
        data = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname,
            "service": self.service,
            "msg": record.getMessage(),
        }
        for key in ("trace_id", "method", "path", "status", "duration_ms"):
            if hasattr(record, key):
                data[key] = getattr(record, key)
        return json.dumps(data)


def setup_observability(app, service_name):
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter(service_name))
    logger = logging.getLogger(service_name)
    logger.handlers = [handler]
    logger.setLevel(logging.INFO)
    logger.propagate = False

    metrics = {"requests_total": 0, "errors_total": 0}

    @app.before_request
    def _start():
        g.start = time.time()
        g.trace_id = request.headers.get("X-Trace-ID", str(uuid.uuid4()))

    @app.after_request
    def _finish(resp):
        ms = round((time.time() - g.start) * 1000, 2)
        metrics["requests_total"] += 1
        if resp.status_code >= 500:
            metrics["errors_total"] += 1
        resp.headers["X-Trace-ID"] = g.trace_id
        logger.info(
            "request",
            extra={
                "trace_id": g.trace_id,
                "method": request.method,
                "path": request.path,
                "status": resp.status_code,
                "duration_ms": ms,
            },
        )
        return resp

    @app.get("/health")
    def health():
        return {"status": "ok", "service": service_name}

    @app.get("/metrics")
    def metrics_view():
        return metrics

    return logger