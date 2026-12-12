from pathlib import Path

import pytest

from tests.po_compile import compile_stale_catalogs

LOCALE_ROOT = Path(__file__).resolve().parent.parent / "locale"


def pytest_configure(config):
    """Compile admin translations before Django loads them (no GNU gettext needed)."""

    compile_stale_catalogs(LOCALE_ROOT)


@pytest.fixture(autouse=True)
def _clear_shared_cache():
    """Each test starts with an empty cache (idempotency keys, login rate limits)."""

    from django.conf import settings
    from django.core.cache import cache

    # Never flush a real Redis: a dev container may run the tests with its own settings.
    in_memory = settings.CACHES["default"]["BACKEND"].endswith("LocMemCache")
    if in_memory:
        cache.clear()
    yield
    if in_memory:
        cache.clear()
