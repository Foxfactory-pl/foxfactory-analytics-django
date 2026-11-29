from __future__ import annotations


class AnalyticsError(Exception):
    """Base class of this package's errors."""


class InvalidEvent(AnalyticsError, ValueError):
    """The event breaks the server's rules (name, props, visitor_id, path, ...).

    ``errors`` maps a field to a code, like the server's ``fields``:
    ``{"name": "invalid", "props.plan": "too_long"}``.
    """

    def __init__(self, errors: dict[str, str]):
        self.errors = errors
        details = ", ".join(f"{k} {v}" for k, v in errors.items())
        super().__init__(f"Invalid analytics event: {details}")


class APIError(AnalyticsError):
    """The analytics server answered with an error (or could not be reached: ``status`` 0)."""

    def __init__(
        self,
        status: int,
        code: str,
        message: str = "",
        fields: dict[str, str] | None = None,
        retry_after: float | None = None,
    ):
        self.status = status
        self.code = code
        self.message = message
        self.fields = fields or {}
        self.retry_after = retry_after
        super().__init__(f"{status} {code}: {message}" if message else f"{status} {code}")

    @property
    def retryable(self) -> bool:
        return self.status == 0 or self.status == 429 or self.status >= 500
