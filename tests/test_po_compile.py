import gettext
import os

from tests.po_compile import build_mo, compile_stale_catalogs, parse_po

PO_TEXT = r'''
msgid ""
msgstr ""
"POT-Creation-Date: 2026-11-04 12:43+0000\n"
"Content-Type: text/plain; charset=UTF-8\n"
"Plural-Forms: nplurals=2; plural=(n != 1);\n"

#: apps/example.py:1
msgid "Save"
msgstr "Зберегти"

#, fuzzy
msgid "Draft"
msgstr "Чернетка"

msgid "Untranslated"
msgstr ""

msgctxt "button"
msgid "Open"
msgstr "Відкрити"

msgid "%(count)s item"
msgid_plural "%(count)s items"
msgstr[0] "%(count)s елемент"
msgstr[1] "%(count)s елементи"

msgid ""
"Long "
"text"
msgstr ""
"Довгий "
"текст"
'''


def test_po_compiler_follows_msgfmt_defaults(tmp_path):
    mo_path = tmp_path / "django.mo"
    mo_path.write_bytes(build_mo(parse_po(PO_TEXT)))
    with mo_path.open("rb") as handle:
        catalog = gettext.GNUTranslations(handle)

    assert catalog.gettext("Save") == "Зберегти"
    assert catalog.gettext("Draft") == "Draft"
    assert catalog.gettext("Untranslated") == "Untranslated"
    assert catalog.pgettext("button", "Open") == "Відкрити"
    assert catalog.ngettext("%(count)s item", "%(count)s items", 3) == "%(count)s елементи"
    assert catalog.gettext("Long text") == "Довгий текст"
    assert "POT-Creation-Date" not in catalog._catalog[""]


def test_only_missing_or_stale_catalogs_are_compiled(tmp_path):
    messages = tmp_path / "uk" / "LC_MESSAGES"
    messages.mkdir(parents=True)
    po_path = messages / "django.po"
    po_path.write_text(PO_TEXT, encoding="utf-8")

    assert compile_stale_catalogs(tmp_path) == [messages / "django.mo"]
    assert compile_stale_catalogs(tmp_path) == []

    newer = (messages / "django.mo").stat().st_mtime + 10
    os.utime(po_path, (newer, newer))
    assert compile_stale_catalogs(tmp_path) == [messages / "django.mo"]
