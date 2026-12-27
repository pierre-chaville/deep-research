"""Content-addressed archive of raw source responses.

The archive is both the HTTP cache and the replay source for tests and evaluations.
Bodies are stored gzipped under ``bodies/<sha[:2]>/<sha>.gz``; ``requests/<key[:2]>/<key>.json``
points each request at the body it last returned.
"""

import gzip
import hashlib
import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

from .database import ROOT, setting

MODES = ("off", "live", "read-through", "replay")
# Never part of a cache key, an index file or a trace: credentials and contact details.
SECRET_PARAMS = frozenset({"api_key", "mailto", "email"})
# Response headers that carry data (paging totals) and must survive replay.
KEPT_HEADERS = ("x-wp-total", "x-wp-totalpages")


class ArchiveMiss(httpx.RequestError):
    """Replay mode found no archived response for the request."""


@dataclass(frozen=True)
class ArchiveEntry:
    request_key: str
    source: str
    url: str
    params: dict[str, str]
    status: int
    content_type: str | None
    fetched_at: str
    body_sha256: str
    bytes: int
    method: str = "GET"
    request_body: dict | None = None  # JSON body of a POST request, part of the request key
    headers: dict[str, str] = field(default_factory=dict)  # KEPT_HEADERS present in the response

    @property
    def body_path(self) -> str:
        return f"bodies/{self.body_sha256[:2]}/{self.body_sha256}.gz"


def public_params(params: dict | None) -> dict[str, str]:
    return {
        key: str(value) for key, value in sorted((params or {}).items()) if key not in SECRET_PARAMS
    }


def request_key(method: str, url: str, params: dict | None, body: dict | None = None) -> str:
    material = [method.upper(), url, public_params(params)]
    if body is not None:  # GET keys stay as they were before POST support
        material.append(body)
    material = json.dumps(material, sort_keys=True)
    return hashlib.sha256(material.encode()).hexdigest()


class Archive:
    def __init__(self, root: Path, mode: str = "live", ttl: timedelta | None = timedelta(hours=24)):
        if mode not in MODES[1:]:
            raise ValueError(f"Archive mode must be one of {', '.join(MODES[1:])}")
        self.root = Path(root)
        self.mode = mode
        self.ttl = ttl

    def lookup(self, key: str) -> tuple[ArchiveEntry, bytes] | None:
        index = self.root / "requests" / key[:2] / f"{key}.json"
        if not index.exists():
            return None
        entry = ArchiveEntry(**json.loads(index.read_text(encoding="utf-8")))
        age = datetime.now(UTC) - datetime.fromisoformat(entry.fetched_at)
        if self.mode == "read-through" and self.ttl is not None and age > self.ttl:
            return None
        body = gzip.decompress((self.root / entry.body_path).read_bytes())
        if hashlib.sha256(body).hexdigest() != entry.body_sha256:
            raise ValueError(f"Archived body {entry.body_sha256} is corrupt")
        return entry, body

    def store(
        self,
        source: str,
        method: str,
        url: str,
        params: dict | None,
        response: httpx.Response,
        request_body: dict | None = None,
    ) -> ArchiveEntry:
        body = response.content
        entry = ArchiveEntry(
            request_key=request_key(method, url, params, request_body),
            source=source,
            url=url,
            params=public_params(params),
            status=response.status_code,
            content_type=response.headers.get("content-type"),
            fetched_at=datetime.now(UTC).isoformat(),
            body_sha256=hashlib.sha256(body).hexdigest(),
            bytes=len(body),
            method=method.upper(),
            request_body=request_body,
            headers={
                name: response.headers[name] for name in KEPT_HEADERS if name in response.headers
            },
        )
        body_file = self.root / entry.body_path
        if not body_file.exists():
            _atomic_write(body_file, gzip.compress(body, mtime=0))
        index = self.root / "requests" / entry.request_key[:2] / f"{entry.request_key}.json"
        _atomic_write(index, json.dumps(asdict(entry), sort_keys=True, indent=1).encode())
        return entry

    @staticmethod
    def replayed(entry: ArchiveEntry, body: bytes) -> httpx.Response:
        headers = dict(entry.headers)
        if entry.content_type:
            headers["content-type"] = entry.content_type
        request = httpx.Request(entry.method, entry.url, params=entry.params)
        return httpx.Response(entry.status, content=body, headers=headers, request=request)


def configured_archive() -> Archive | None:
    """Build the archive from GENE_RESEARCH_HTTP_MODE, GENE_RESEARCH_ARCHIVE_DIR and GENE_RESEARCH_HTTP_CACHE_TTL_HOURS."""
    mode = setting("GENE_RESEARCH_HTTP_MODE") or "live"
    if mode not in MODES:
        raise ValueError(
            f"GENE_RESEARCH_HTTP_MODE must be one of {', '.join(MODES)}, not {mode!r}."
        )
    if mode == "off":
        return None
    hours = setting("GENE_RESEARCH_HTTP_CACHE_TTL_HOURS") or "24"
    try:
        ttl = timedelta(hours=float(hours))
    except ValueError:
        raise ValueError("GENE_RESEARCH_HTTP_CACHE_TTL_HOURS must be a number of hours.") from None
    root = Path(setting("GENE_RESEARCH_ARCHIVE_DIR") or ROOT / "data" / "raw")
    return Archive(root, mode, ttl)


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(data)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
