"""Tiny cancellable JSON-over-HTTPS helper built on the standard library."""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request

from .base import BrainError

RETRY_STATUS = {408, 429, 500, 502, 503, 504, 529}
RETRIES = 2


class HTTPFailure(BrainError):
    def __init__(self, message: str, status: int = 0):
        super().__init__(message, retryable=status in RETRY_STATUS or status == 0)
        self.status = status


def _once(url: str, body: dict | None, headers: dict, timeout: float, result: dict) -> None:
    where = url.split("?")[0]
    try:
        req = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode("utf-8"),
                                     method="GET" if body is None else "POST",
                                     headers={"Content-Type": "application/json", **headers})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            result["data"] = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:600]
        try:
            result["wait"] = min(float(e.headers.get("Retry-After") or 0), 10)
        except ValueError:
            pass
        hint = {401: "The API key was rejected. ", 403: "The API key has no access. ",
                429: "Rate limit or quota reached. "}.get(e.code, "")
        result["error"] = HTTPFailure(f"{hint}HTTP {e.code} from {where}: {detail}", e.code)
    except Exception as e:  # network errors, timeouts, bad JSON
        result["error"] = HTTPFailure(f"request to {where} failed: {e}")


def request_json(url: str, body: dict | None, headers: dict, timeout: float, cancelled=None) -> dict:
    """POST `body` (or GET when it is None). Retries brief outages and rate limits."""
    for attempt in range(RETRIES + 1):
        result: dict = {}
        t = threading.Thread(target=_once, args=(url, body, headers, timeout, result), daemon=True)
        t.start()
        while t.is_alive():
            t.join(0.1)
            if cancelled and cancelled():
                raise BrainError("cancelled")
        err = result.get("error")
        if err is None:
            return result["data"]
        # a refused connection to a local server won't fix itself; brief HTTP errors might
        if attempt == RETRIES or err.status not in RETRY_STATUS:
            raise err
        end = time.monotonic() + max(result.get("wait", 0), 0.8 * 2 ** attempt)
        while time.monotonic() < end:
            if cancelled and cancelled():
                raise BrainError("cancelled")
            time.sleep(0.05)
    raise AssertionError("unreachable")


def post_json(url: str, body: dict, headers: dict, timeout: float, cancelled=None) -> dict:
    return request_json(url, body, headers, timeout, cancelled)
