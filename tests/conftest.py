from pathlib import Path

from tests.po_compile import compile_stale_catalogs

LOCALE_ROOT = Path(__file__).resolve().parent.parent / "locale"


def pytest_configure(config):
    """Compile admin translations before Django loads them (no GNU gettext needed)."""

    compile_stale_catalogs(LOCALE_ROOT)
