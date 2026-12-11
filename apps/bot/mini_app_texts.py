"""Partner wording for the Telegram Mini App (decision 2026-12-11).

The app's own texts live in ``frontend/src/i18n/<language>.json``; partners override
single keys per language in admin. An override may use only the ``{placeholders}``
of the default text, so the app never shows an unfilled placeholder.
"""

from __future__ import annotations

import json
import re
from functools import cache

from django.conf import settings
from django.core.exceptions import ValidationError

MINI_APP_TEXT_LANGUAGES = ("uk", "ru", "en")
MAX_MINI_APP_TEXT_LENGTH = 500
PLACEHOLDER_RE = re.compile(r"\{(\w+)\}")


@cache
def default_mini_app_texts(language: str) -> dict[str, str]:
    """The app's built-in texts for one language, as the frontend ships them."""

    if language not in MINI_APP_TEXT_LANGUAGES:
        raise ValueError(f"Unsupported Mini App language: {language}")
    path = settings.BASE_DIR / "frontend" / "src" / "i18n" / f"{language}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def clean_mini_app_text(*, language: str, key: str, value: str) -> str:
    """Return the stripped override, or "" when it equals the default (no override)."""

    defaults = default_mini_app_texts(language)
    if key not in defaults:
        raise ValidationError({key: "Unknown Mini App text."})
    cleaned = (value or "").strip()
    if not cleaned or cleaned == defaults[key]:
        return ""
    if len(cleaned) > MAX_MINI_APP_TEXT_LENGTH:
        raise ValidationError(
            {key: f"Keep this text within {MAX_MINI_APP_TEXT_LENGTH} characters."}
        )
    allowed = set(PLACEHOLDER_RE.findall(defaults[key]))
    unknown = sorted(set(PLACEHOLDER_RE.findall(cleaned)) - allowed)
    if unknown:
        raise ValidationError(
            {key: "Unknown placeholder: " + ", ".join("{" + name + "}" for name in unknown)}
        )
    return cleaned


def mini_app_text_groups(language: str) -> dict[str, list[str]]:
    """Keys grouped by their first segment, in file order (for the admin editor)."""

    groups: dict[str, list[str]] = {}
    for key in default_mini_app_texts(language):
        groups.setdefault(key.split(".", 1)[0], []).append(key)
    return groups
