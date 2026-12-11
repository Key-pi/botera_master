"""Error responses of the App API.

Every error body is ``{"code": ..., "message": ..., "fields": {...}}``. ``code`` is
stable and the client translates it; ``message`` is an English hint for logs and
developers, never shown as is.
"""

from __future__ import annotations


class AppApiError(Exception):
    """An error with an HTTP status and a stable code."""

    def __init__(self, *, status: int, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.status = status
        self.code = code
        self.message = message or code


def error_body(*, code: str, message: str = "", fields: dict | None = None) -> dict:
    return {"code": code, "message": message or code, "fields": fields or {}}
