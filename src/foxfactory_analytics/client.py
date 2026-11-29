"""The HTTP client of POST /api/v1/events (standard library only)."""

from __future__ import annotations

import json
import logging
import random
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from . import __version__
from .conf import Config, get_config
from .events import Event
from .exceptions import APIError

logger = logging.getLogger("foxfactory_analytics")

USER_AGENT = f"foxfactory-analytics-django/{__version__}"
MAX_BACKOFF = 30.0


@dataclass
class SendResult:
    accepted: int = 0
    duplicates: int = 0
    # Events the server rejected (422) or that could not be delivered at all.
    failed: int = 0

    def __iadd__(self, other: SendResult) -> SendResult:
        self.accepted += other.accepted
        self.duplicates += other.duplicates
        self.failed += other.failed
        return self


class Client:
    """Sends lists of events. ``send()`` retries network errors, 5xx and 429 (honouring
    ``Retry-After``), splits a batch the server finds too large, and on a 422 resends the
    events that were valid. With ``raise_errors=False`` (the default) it logs and returns
    instead of raising, so analytics can never break the caller."""

    def __init__(self, config: Config | None = None, *, sleep=None):
        self.config = config or get_config()
        self._sleep = sleep or (lambda seconds: time.sleep(seconds))

    # -- public ---------------------------------------------------------------------------

    def send(self, events: list[Event], *, raise_errors: bool = False) -> SendResult:
        result = SendResult()
        size = self.config.batch_size
        for i in range(0, len(events), size):
            result += self._send_batch(events[i : i + size], raise_errors)
        return result

    # -- internals ------------------------------------------------------------------------

    def _send_batch(self, events: list[Event], raise_errors: bool) -> SendResult:
        if not events:
            return SendResult()
        attempt = 0
        while True:
            try:
                data = self.post(events)
                return SendResult(
                    accepted=int(data.get("accepted", len(events))),
                    duplicates=int(data.get("duplicates", 0)),
                )
            except APIError as err:
                if err.status == 413 and len(events) > 1:
                    half = len(events) // 2
                    out = self._send_batch(events[:half], raise_errors)
                    out += self._send_batch(events[half:], raise_errors)
                    return out
                if err.status == 422 and err.code == "validation_failed":
                    return self._salvage(events, err, raise_errors)
                if err.retryable and attempt < self.config.max_retries:
                    delay = self._delay(err, attempt)
                    logger.info(
                        "Analytics: %s, retrying %d events in %.1fs", err, len(events), delay
                    )
                    self._sleep(delay)
                    attempt += 1
                    continue
                if raise_errors:
                    raise
                logger.error("Analytics: dropping %d events: %s", len(events), err)
                return SendResult(failed=len(events))

    def _salvage(self, events: list[Event], err: APIError, raise_errors: bool) -> SendResult:
        """One bad event rejects the whole batch: resend the others."""
        bad: set[int] = set()
        for key in err.fields:
            parts = key.split(".")
            if len(events) > 1 and parts[0] == "events" and len(parts) > 1 and parts[1].isdigit():
                bad.add(int(parts[1]))
        if raise_errors:
            raise err
        if not bad or len(bad) >= len(events) or len(events) == 1:
            logger.error("Analytics: server rejected %d events: %s", len(events), err.fields)
            return SendResult(failed=len(events))
        for i in sorted(bad):
            if i < len(events):
                logger.error(
                    "Analytics: server rejected event %r: %s",
                    events[i].name,
                    {k: v for k, v in err.fields.items() if k.startswith(f"events.{i}.")},
                )
        good = [e for i, e in enumerate(events) if i not in bad]
        out = self._send_batch(good, raise_errors)
        out.failed += len(events) - len(good)
        return out

    def _delay(self, err: APIError, attempt: int) -> float:
        if err.retry_after is not None:
            return min(float(err.retry_after), 60.0)
        return min(MAX_BACKOFF, (2**attempt) * 0.5) * (0.5 + random.random() / 2)

    def post(self, events: list[Event]) -> dict[str, Any]:
        """One request; returns the JSON body of a 2xx or raises APIError."""
        if not self.config.api_key:
            raise APIError(401, "api_key.missing", "FOXFACTORY_ANALYTICS['API_KEY'] is not set")
        if len(events) == 1:
            body: dict[str, Any] = events[0].to_dict()
        else:
            body = {"events": [e.to_dict() for e in events]}
        request = urllib.request.Request(
            self.config.events_url,
            data=json.dumps(body, separators=(",", ":")).encode(),
            method="POST",
            headers={
                "Authorization": f"Bearer {self.config.api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": USER_AGENT,
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.config.timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as http_err:
            raise _api_error(http_err.code, http_err.headers, _read(http_err)) from None
        except (urllib.error.URLError, OSError, TimeoutError) as net_err:
            reason = getattr(net_err, "reason", net_err)
            raise APIError(0, "network_error", str(reason)) from None
        try:
            data = json.loads(raw or b"{}")
        except ValueError:
            data = {}
        return data if isinstance(data, dict) else {}


def _read(err: urllib.error.HTTPError) -> bytes:
    try:
        return err.read()
    except Exception:  # noqa: BLE001
        return b""


def _api_error(status: int, headers: Any, raw: bytes) -> APIError:
    try:
        data = json.loads(raw or b"{}")
    except ValueError:
        data = {}
    error = data.get("error", {}) if isinstance(data, dict) else {}
    if not isinstance(error, dict):
        error = {}
    retry_after = error.get("retry_after")
    header = headers.get("Retry-After") if headers is not None else None
    if retry_after is None and header:
        try:
            retry_after = float(header)
        except ValueError:
            retry_after = None
    fields = error.get("fields") if isinstance(error.get("fields"), dict) else {}
    return APIError(
        status,
        str(error.get("code") or f"http_{status}"),
        str(error.get("message") or ""),
        fields=fields,
        retry_after=float(retry_after) if retry_after is not None else None,
    )
