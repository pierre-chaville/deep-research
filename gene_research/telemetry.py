"""Structured run traces as JSONL spans.

Field names follow the shape of OpenTelemetry spans (trace/run id, span id, parent id, kind,
name, start, duration, status, attributes) so an OTLP exporter can be added later.
"""

import json
import threading
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path

_current_span: ContextVar[str | None] = ContextVar("gene_research_current_span", default=None)


class Tracer:
    def __init__(self, path: Path, run_id: str | None = None):
        self.path = Path(path)
        self.run_id = run_id or uuid.uuid4().hex
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def span(self, kind: str, name: str, **attributes):
        """Record one span. The caller may add attributes to the yielded dict."""
        span_id = uuid.uuid4().hex[:16]
        parent_id = _current_span.get()
        token = _current_span.set(span_id)
        started_at = datetime.now(UTC).isoformat()
        start = time.perf_counter()
        status, error = "ok", None
        try:
            yield attributes
        except BaseException as exc:
            status, error = "error", type(exc).__name__
            raise
        finally:
            _current_span.reset(token)
            self._write(
                {
                    "run_id": self.run_id,
                    "span_id": span_id,
                    "parent_id": parent_id,
                    "kind": kind,
                    "name": name,
                    "start": started_at,
                    "duration_ms": round((time.perf_counter() - start) * 1000, 3),
                    "status": status,
                    "error": error,
                    "attributes": attributes,
                }
            )

    def _write(self, record: dict) -> None:
        line = json.dumps(record, ensure_ascii=False, default=str)
        with self._lock, self.path.open("a", encoding="utf-8") as file:
            file.write(line + "\n")
