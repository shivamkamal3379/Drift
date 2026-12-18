"""Tiny cancellable JSON-over-HTTPS helper built on the standard library."""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request

from .base import BrainError


def post_json(url: str, body: dict, headers: dict, timeout: float, cancelled=None) -> dict:
    result: dict = {}

    def _do():
        req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                     headers={"Content-Type": "application/json", **headers})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                result["data"] = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:600]
            result["error"] = f"HTTP {e.code} from {url.split('?')[0]}: {detail}"
        except Exception as e:  # network errors, timeouts, bad JSON
            result["error"] = f"request to {url.split('?')[0]} failed: {e}"

    t = threading.Thread(target=_do, daemon=True)
    t.start()
    while t.is_alive():
        t.join(0.2)
        if cancelled and cancelled():
            raise BrainError("cancelled")
    if "error" in result:
        raise BrainError(result["error"])
    return result["data"]
