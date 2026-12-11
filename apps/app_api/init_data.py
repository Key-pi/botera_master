"""Validate Telegram Mini App ``initData`` with the partner bot's token.

Telegram signs ``initData`` with a key derived from the bot token:
``secret_key = HMAC_SHA256(key="WebAppData", msg=bot_token)`` and
``hash = hex(HMAC_SHA256(key=secret_key, msg=data_check_string))``, where the
data-check-string is every received field except ``hash``, sorted by key, as
``key=value`` lines joined by ``\\n``. A valid hash proves the data was signed for
exactly this bot.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from datetime import timezone as datetime_timezone
from urllib.parse import parse_qsl

MAX_INIT_DATA_LENGTH = 4096
INIT_DATA_MAX_AGE = timedelta(minutes=10)
INIT_DATA_FUTURE_SKEW = timedelta(minutes=1)


class InitDataError(Exception):
    """initData is malformed, forged, or too old."""


@dataclass(frozen=True, slots=True)
class TelegramInitData:
    """The trusted part of validated initData."""

    telegram_user_id: int
    first_name: str
    last_name: str
    username: str
    language_code: str
    is_premium: bool
    allows_write_to_pm: bool
    auth_date: datetime
    start_param: str


def validate_init_data(
    init_data: str,
    *,
    bot_token: str,
    now: datetime | None = None,
    max_age: timedelta = INIT_DATA_MAX_AGE,
) -> TelegramInitData:
    """Return the user from ``init_data`` or raise ``InitDataError``."""

    if not init_data or len(init_data) > MAX_INIT_DATA_LENGTH:
        raise InitDataError("initData is missing or too long.")
    try:
        pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=True)
    except ValueError as exc:
        raise InitDataError("initData is not a query string.") from exc
    fields: dict[str, str] = {}
    for key, value in pairs:
        if key in fields:
            raise InitDataError("initData repeats a field.")
        fields[key] = value
    received_hash = fields.pop("hash", "")
    if not received_hash:
        raise InitDataError("initData has no hash.")
    data_check_string = "\n".join(f"{key}={fields[key]}" for key in sorted(fields))
    secret_key = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    expected_hash = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected_hash, received_hash.lower()):
        raise InitDataError("initData hash does not match this bot.")

    current_time = now or datetime.now(tz=datetime_timezone.utc)
    try:
        auth_date = datetime.fromtimestamp(int(fields["auth_date"]), tz=datetime_timezone.utc)
    except (KeyError, ValueError, OverflowError, OSError) as exc:
        raise InitDataError("initData has no valid auth_date.") from exc
    if auth_date < current_time - max_age or auth_date > current_time + INIT_DATA_FUTURE_SKEW:
        raise InitDataError("initData is too old.")

    try:
        user = json.loads(fields["user"])
        telegram_user_id = int(user["id"])
    except (KeyError, ValueError, TypeError) as exc:
        raise InitDataError("initData has no valid user.") from exc
    if not isinstance(user, dict) or telegram_user_id <= 0:
        raise InitDataError("initData has no valid user.")
    return TelegramInitData(
        telegram_user_id=telegram_user_id,
        first_name=str(user.get("first_name") or "")[:255],
        last_name=str(user.get("last_name") or "")[:255],
        username=str(user.get("username") or "")[:255],
        language_code=str(user.get("language_code") or "")[:16],
        is_premium=bool(user.get("is_premium")),
        allows_write_to_pm=user.get("allows_write_to_pm") is True,
        auth_date=auth_date,
        start_param=str(fields.get("start_param") or "")[:512],
    )


def sign_init_data_for_tests(fields: dict[str, str], *, bot_token: str) -> str:
    """Build initData the way Telegram does; used by tests and local tooling only."""

    from urllib.parse import urlencode

    data_check_string = "\n".join(f"{key}={fields[key]}" for key in sorted(fields))
    secret_key = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    signature = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()
    return urlencode({**fields, "hash": signature})
