import time

import httpx

RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})


class HttpGateway:
    """Single entry point for outbound source requests: per-host spacing and bounded retries."""

    def __init__(self, client: httpx.Client):
        self.client = client
        self.last_request = {}

    def get(self, url, params=None) -> httpx.Response:
        host = httpx.URL(url).host
        for attempt in range(3):
            time.sleep(max(0, self.last_request.get(host, 0) + 0.4 - time.monotonic()))
            self.last_request[host] = time.monotonic()
            try:
                response = self.client.get(url, params=params)
                if response.status_code not in RETRY_STATUSES:
                    return response.raise_for_status()
                if attempt == 2:
                    response.raise_for_status()
                retry = response.headers.get("Retry-After", "")
                if retry.isdecimal() and int(retry) > 10:
                    response.raise_for_status()
                delay = int(retry) if retry.isdecimal() else 2**attempt
            except httpx.TransportError:
                if attempt == 2:
                    raise
                delay = 2**attempt
            time.sleep(delay)
