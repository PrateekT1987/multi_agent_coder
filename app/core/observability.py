"""Structured JSON logging, correlation IDs, and Prometheus-style metrics.

Everything here is standard library only so it works in the API process, the
durable worker threads, and the sandbox launcher without extra dependencies.
Logs intentionally record identifiers and outcomes, never API keys, task text,
or generated file contents.
"""

from __future__ import annotations

import json
import logging
import re
import sys
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
run_id_var: ContextVar[str | None] = ContextVar("run_id", default=None)

REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
HISTOGRAM_BUCKETS = (0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0, 300.0, 1200.0)

_LOG_RECORD_RESERVED = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {
    "message",
    "asctime",
    "taskName",
}


def current_request_id() -> str | None:
    return request_id_var.get()


def current_run_id() -> str | None:
    return run_id_var.get()


@contextmanager
def bind_run_id(run_id: str) -> Iterator[None]:
    """Attach a run id to every log line and metric emitted in this context."""
    token = run_id_var.set(run_id)
    try:
        yield
    finally:
        run_id_var.reset(token)


@contextmanager
def bind_request_id(request_id: str | None) -> Iterator[None]:
    """Attach a request id in a worker thread (returns the contextvar token)."""
    token = request_id_var.set(_normalise_request_id(request_id))
    try:
        yield
    finally:
        request_id_var.reset(token)


def _normalise_request_id(raw: str | None) -> str | None:
    if not raw:
        return None
    candidate = raw.strip()
    return candidate if REQUEST_ID_RE.match(candidate) else None


class JsonFormatter(logging.Formatter):
    """One JSON object per log line with correlation fields and safe extras."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        request_id = getattr(record, "request_id", None) or current_request_id()
        run_id = getattr(record, "run_id", None) or current_run_id()
        if request_id:
            payload["request_id"] = request_id
        if run_id:
            payload["run_id"] = run_id
        for key, value in record.__dict__.items():
            if key in _LOG_RECORD_RESERVED or key.startswith("_") or key in payload:
                continue
            if key in {"request_id", "run_id"}:
                continue
            try:
                json.dumps(value)
                payload[key] = value
            except (TypeError, ValueError):
                payload[key] = str(value)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str, separators=(",", ":"))


class JsonLogHandler(logging.StreamHandler):
    pass


def configure_logging(level: str | None = None) -> None:
    """Install a single structured handler on the root logger (idempotent)."""
    from app.core.config import settings

    resolved = (level or settings.log_level or "INFO").upper()
    numeric = getattr(logging, resolved, logging.INFO)
    root = logging.getLogger()
    root.setLevel(numeric)
    for handler in root.handlers:
        if getattr(handler, "_multi_agent_json", False):
            handler.setLevel(numeric)
            return
    handler = JsonLogHandler(sys.stdout)
    handler._multi_agent_json = True  # type: ignore[attr-defined]
    handler.setFormatter(JsonFormatter())
    handler.setLevel(numeric)
    root.addHandler(handler)


def _label_key(labels: dict[str, str] | None) -> tuple[tuple[str, str], ...]:
    return tuple(sorted((str(k), str(v)) for k, v in (labels or {}).items()))


def _escape_label(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _render_labels(labels: dict[str, str] | None, extra: dict[str, str] | None = None) -> str:
    merged = dict(labels or {})
    if extra:
        merged.update(extra)
    if not merged:
        return ""
    body = ",".join(f'{key}="{_escape_label(value)}"' for key, value in sorted(merged.items()))
    return "{" + body + "}"


class Metrics:
    """Small thread-safe Prometheus text-format registry.

    Counters are monotonic; gauges are set explicitly by the store/worker; and
    histograms use fixed latency buckets shared by requests, runs, and sandbox
    executions.
    """

    def __init__(self, buckets: tuple[float, ...] = HISTOGRAM_BUCKETS) -> None:
        self._lock = threading.Lock()
        self._counters: dict[tuple[str, tuple[tuple[str, str], ...]], float] = {}
        self._gauges: dict[tuple[str, tuple[tuple[str, str], ...]], float] = {}
        self._histograms: dict[tuple[str, tuple[tuple[str, str], ...]], dict[str, Any]] = {}
        self._buckets = buckets

    def reset(self) -> None:
        with self._lock:
            self._counters.clear()
            self._gauges.clear()
            self._histograms.clear()

    def inc(self, name: str, value: float = 1.0, labels: dict[str, str] | None = None) -> None:
        key = (name, _label_key(labels))
        with self._lock:
            self._counters[key] = self._counters.get(key, 0.0) + value

    def set_gauge(self, name: str, value: float, labels: dict[str, str] | None = None) -> None:
        key = (name, _label_key(labels))
        with self._lock:
            self._gauges[key] = float(value)

    def observe(self, name: str, value: float, labels: dict[str, str] | None = None) -> None:
        key = (name, _label_key(labels))
        with self._lock:
            hist = self._histograms.get(key)
            if hist is None:
                hist = {
                    "buckets": {bucket: 0 for bucket in self._buckets},
                    "sum": 0.0,
                    "count": 0,
                }
                self._histograms[key] = hist
            hist["sum"] += float(value)
            hist["count"] += 1
            for bucket in self._buckets:
                if value <= bucket:
                    hist["buckets"][bucket] += 1

    def counter_value(self, name: str, labels: dict[str, str] | None = None) -> float:
        with self._lock:
            return self._counters.get((name, _label_key(labels)), 0.0)

    def gauge_value(self, name: str, labels: dict[str, str] | None = None) -> float:
        with self._lock:
            return self._gauges.get((name, _label_key(labels)), 0.0)

    def render(self) -> str:
        lines: list[str] = []
        with self._lock:
            counters = sorted(self._counters.items())
            gauges = sorted(self._gauges.items())
            histograms = [
                (
                    key,
                    {
                        "buckets": dict(hist["buckets"]),
                        "sum": hist["sum"],
                        "count": hist["count"],
                    },
                )
                for key, hist in sorted(self._histograms.items())
            ]

        for (name, labels), value in counters:
            rendered = _render_labels(dict(labels))
            lines.append(f"# TYPE {name} counter")
            lines.append(f"{name}{rendered} {value:g}")
        for (name, labels), value in gauges:
            rendered = _render_labels(dict(labels))
            lines.append(f"# TYPE {name} gauge")
            lines.append(f"{name}{rendered} {value:g}")
        for (name, labels), hist in histograms:
            base = dict(labels)
            lines.append(f"# TYPE {name} histogram")
            for bucket, count in hist["buckets"].items():
                le = f"{bucket:g}"
                lines.append(f"{name}_bucket{_render_labels(base, {'le': le})} {count:g}")
            lines.append(f"{name}_bucket{_render_labels(base, {'le': '+Inf'})} {hist['count']:g}")
            lines.append(f"{name}_sum{_render_labels(base)} {hist['sum']:g}")
            lines.append(f"{name}_count{_render_labels(base)} {hist['count']:g}")
        return "\n".join(lines) + ("\n" if lines else "")


METRICS = Metrics()


def new_request_id() -> str:
    return uuid.uuid4().hex


def parse_request_id(raw: str | None) -> str:
    return _normalise_request_id(raw) or new_request_id()


class ObservabilityMiddleware:
    """ASGI middleware: correlation ID propagation, access logs, HTTP metrics."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        logger = logging.getLogger("app.http")
        raw_request_id = None
        for key, value in scope.get("headers") or []:
            if key.lower() == b"x-request-id":
                raw_request_id = value.decode("latin-1", errors="ignore")
                break
        request_id = parse_request_id(raw_request_id)
        token = request_id_var.set(request_id)
        started = time.perf_counter()
        status_code = 500
        method = str(scope.get("method", "GET"))

        async def send_wrapper(message: dict[str, Any]) -> None:
            nonlocal status_code
            if message.get("type") == "http.response.start":
                status_code = int(message.get("status", 500))
                headers = list(message.get("headers") or [])
                if not any(k.lower() == b"x-request-id" for k, _ in headers):
                    headers.append((b"x-request-id", request_id.encode("ascii")))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception:
            logger.exception(
                "http_request_failed",
                extra={"method": method, "path": scope.get("path", "")},
            )
            raise
        finally:
            duration = time.perf_counter() - started
            route = scope.get("route")
            path_template = getattr(route, "path", None) or scope.get("path", "unknown")
            METRICS.inc(
                "http_requests_total",
                labels={"method": method, "path": path_template, "status": str(status_code)},
            )
            METRICS.observe(
                "http_request_duration_seconds",
                duration,
                labels={"method": method, "path": path_template},
            )
            logger.info(
                "http_request",
                extra={
                    "method": method,
                    "path": path_template,
                    "status": status_code,
                    "duration_ms": round(duration * 1000, 2),
                },
            )
            request_id_var.reset(token)


def log_llm_call(result: str, duration: float) -> None:
    """Record an LLM call outcome without logging prompts or completions."""
    METRICS.inc("llm_calls_total", labels={"result": result})
    METRICS.observe("llm_call_duration_seconds", duration, labels={"result": result})
