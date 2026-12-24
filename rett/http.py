import time
from contextlib import nullcontext
from dataclasses import dataclass

import httpx

from .archive import Archive, ArchiveEntry, ArchiveMiss, public_params, request_key
from .telemetry import Tracer

RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})


@dataclass(frozen=True)
class Policy:
    min_interval: float = 0.4  # seconds between requests to the same host
    attempts: int = 3
    max_retry_after: int = 10  # give up instead of waiting longer than this


POLICIES = {
    # NCBI allows 3 requests/s without an API key (10/s with one: see NCBI_WITH_KEY).
    "eutils.ncbi.nlm.nih.gov": Policy(min_interval=0.34),
    # OpenAlex allows 10 requests/s without a key; stay well below to spare the daily budget.
    "api.openalex.org": Policy(min_interval=0.2),
    # bioRxiv publishes no limit; be polite.
    "api.biorxiv.org": Policy(min_interval=1.0),
    # ClinicalTrials.gov answered 429 to a burst of per-trial requests at 0.4 s spacing
    # (watch refresh of tracked trials); about one request a second, one more retry.
    "clinicaltrials.gov": Policy(min_interval=1.2, attempts=4),
    # CTIS public portal API: undocumented, so stay slow.
    "euclinicaltrials.eu": Policy(min_interval=1.0),
    # Organization sites: at most one request every 5 s (IRSF robots.txt asks for 3 s).
    "reverserett.org": Policy(min_interval=5.0),
    "www.rettsyndrome.org": Policy(min_interval=5.0),
    # LLM provider: no spacing needed; allow longer Retry-After waits on rate limits.
    "openrouter.ai": Policy(min_interval=0.0, max_retry_after=60),
}

NCBI_WITH_KEY = {"eutils.ncbi.nlm.nih.gov": Policy(min_interval=0.1)}


class HttpGateway:
    """Single entry point for outbound source requests.

    It applies the per-host policy, serves or records responses through the archive,
    traces every call and counts the requests actually sent (`calls`).
    """

    def __init__(
        self,
        client: httpx.Client,
        archive: Archive | None = None,
        tracer: Tracer | None = None,
        policies: dict[str, Policy] = POLICIES,
        sleep=time.sleep,
    ):
        self.client = client
        self.archive = archive
        self.tracer = tracer
        self.policies = policies
        self.sleep = sleep
        self.last_request = {}
        self.calls = 0
        self.archived: list[ArchiveEntry] = []

    def get(self, url, params=None) -> httpx.Response:
        return self.request("GET", url, params)

    def post(self, url, json: dict, params=None, headers=None) -> httpx.Response:
        """POST a JSON body: search APIs that require POST (CTIS) and LLM calls (llm.py).

        Headers carry credentials, so they never reach archive keys, index files or traces.
        """
        return self.request("POST", url, params, json, headers)

    def request(self, method, url, params=None, json=None, headers=None) -> httpx.Response:
        host = httpx.URL(url).host
        span = (
            self.tracer.span("http", host, method=method, url=url, params=public_params(params))
            if self.tracer
            else nullcontext({})
        )
        with span as attributes:
            if self.archive and self.archive.mode != "live":
                key = request_key(method, url, params, json)
                if hit := self.archive.lookup(key):
                    entry, body = hit
                    attributes.update(cache_hit=True, status=entry.status, bytes=entry.bytes)
                    return Archive.replayed(entry, body)
                if self.archive.mode == "replay":
                    raise ArchiveMiss(f"No archived response for {url}", request=None)
            response = self._fetch(host, method, url, params, json, headers, attributes)
            attributes.update(cache_hit=False, status=response.status_code)
            attributes["bytes"] = len(response.content)
            if self.archive:
                self.archived.append(self.archive.store(host, method, url, params, response, json))
            return response

    def _fetch(self, host, method, url, params, json, headers, attributes) -> httpx.Response:
        policy = self.policies.get(host, Policy())
        for attempt in range(policy.attempts):
            attributes["attempts"] = attempt + 1
            self.sleep(
                max(0, self.last_request.get(host, 0) + policy.min_interval - time.monotonic())
            )
            self.last_request[host] = time.monotonic()
            self.calls += 1
            last = attempt == policy.attempts - 1
            try:
                response = self.client.request(
                    method, url, params=params, json=json, headers=headers
                )
                if response.status_code not in RETRY_STATUSES:
                    return response.raise_for_status()
                if last:
                    response.raise_for_status()
                retry = response.headers.get("Retry-After", "")
                if retry.isdecimal() and int(retry) > policy.max_retry_after:
                    response.raise_for_status()
                delay = int(retry) if retry.isdecimal() else 2**attempt
            except httpx.TransportError:
                if last:
                    raise
                delay = 2**attempt
            self.sleep(delay)
