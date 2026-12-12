"""Idempotency keys for App API create endpoints (shared Redis cache, 2026-12-11).

The client sends ``Idempotency-Key`` with every create request and reuses it when it
retries. The first request runs; a repeat with the same key and body gets the stored
response; a repeat while the first still runs gets ``409 request_in_progress``; the
same key with a different body gets ``422 idempotency_key_reused``. A failed request
stores nothing, so it can be retried with the same key.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from datetime import timedelta

from django.core.cache import cache

from apps.app_api.errors import AppApiError
from apps.app_api.sessions import AppSession

IDEMPOTENCY_KEY_HEADER = "Idempotency-Key"
IDEMPOTENCY_KEY_RE = re.compile(r"^[A-Za-z0-9_.:-]{8,128}$")
STORED_RESPONSE_TTL = timedelta(hours=24)
IN_PROGRESS_TTL = timedelta(minutes=1)
_IN_PROGRESS = "in-progress"


def run_idempotent(
    request,
    *,
    scope: str,
    payload: dict,
    handler: Callable[[], tuple[int, dict]],
) -> tuple[int, dict]:
    """Run ``handler`` once per (user, partner, scope, key); return ``(status, body)``."""

    key = (request.headers.get(IDEMPOTENCY_KEY_HEADER) or "").strip()
    if not IDEMPOTENCY_KEY_RE.fullmatch(key):
        raise AppApiError(
            status=400,
            code="idempotency_key_required",
            message="Send an Idempotency-Key header of 8-128 safe characters.",
        )
    session: AppSession = request.auth
    cache_key = ":".join(
        [
            "app_api:idempotency",
            str(session.partner.id),
            str(session.telegram_identity.telegram_user_id),
            scope,
            key,
        ]
    )
    fingerprint = hashlib.sha256(
        json.dumps(payload, sort_keys=True, default=str).encode()
    ).hexdigest()
    stored = cache.get(cache_key)
    if stored is None and cache.add(
        cache_key,
        {"state": _IN_PROGRESS, "fingerprint": fingerprint},
        timeout=int(IN_PROGRESS_TTL.total_seconds()),
    ):
        try:
            status, body = handler()
        except Exception:
            cache.delete(cache_key)
            raise
        cache.set(
            cache_key,
            {"state": "done", "fingerprint": fingerprint, "status": status, "body": body},
            timeout=int(STORED_RESPONSE_TTL.total_seconds()),
        )
        return status, body
    stored = stored or cache.get(cache_key)
    if not stored:
        raise AppApiError(
            status=409,
            code="request_in_progress",
            message="The same request is still running.",
        )
    if stored.get("fingerprint") != fingerprint:
        raise AppApiError(
            status=422,
            code="idempotency_key_reused",
            message="This Idempotency-Key was used for a different request.",
        )
    if stored.get("state") != "done":
        raise AppApiError(
            status=409,
            code="request_in_progress",
            message="The same request is still running.",
        )
    return stored["status"], stored["body"]
