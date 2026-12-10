"""Compile gettext `.po` catalogs to `.mo` without GNU gettext.

Compiled translations are not committed (`locale/*/LC_MESSAGES/*.mo` is
gitignored); the Docker image build and the local Compose `init` service run
`compilemessages`. A bare host checkout has neither, so the test session compiles
the catalogs with this small compiler before Django loads translations. It
follows GNU `msgfmt` defaults: fuzzy and untranslated entries are left out,
the header is always kept, and contexts and plural forms are supported.
"""

from __future__ import annotations

import ast
import struct
from pathlib import Path

MO_MAGIC = 0x950412DE


def parse_po(text: str) -> dict[bytes, bytes]:
    """Return the `.mo` key/value pairs for one `.po` catalog."""

    messages: dict[bytes, bytes] = {}
    entry: dict[str, object] = {}
    section: tuple[str, int | None] | None = None
    fuzzy = False

    def flush() -> None:
        nonlocal entry, fuzzy
        if "msgid" in entry:
            _add_entry(messages, entry, fuzzy=fuzzy)
        entry = {}
        fuzzy = False

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#"):
            if section is not None and "msgstr" in entry:
                flush()
                section = None
            if line.startswith("#,") and "fuzzy" in line:
                fuzzy = True
            continue
        if line.startswith("msgctxt "):
            if "msgstr" in entry:
                flush()
            entry["msgctxt"] = _unquote(line[len("msgctxt ") :])
            section = ("msgctxt", None)
        elif line.startswith("msgid_plural "):
            entry["msgid_plural"] = _unquote(line[len("msgid_plural ") :])
            section = ("msgid_plural", None)
        elif line.startswith("msgid "):
            if "msgstr" in entry:
                flush()
            entry["msgid"] = _unquote(line[len("msgid ") :])
            section = ("msgid", None)
        elif line.startswith("msgstr["):
            index_text, _, value = line[len("msgstr[") :].partition("]")
            index = int(index_text)
            plurals = entry.setdefault("msgstr", {})
            plurals[index] = _unquote(value.strip())
            section = ("msgstr", index)
        elif line.startswith("msgstr "):
            entry["msgstr"] = {0: _unquote(line[len("msgstr ") :])}
            section = ("msgstr", 0)
        elif line.startswith('"') and section is not None:
            name, index = section
            if name == "msgstr":
                entry["msgstr"][index] += _unquote(line)
            else:
                entry[name] += _unquote(line)
    flush()
    return messages


def _add_entry(messages: dict[bytes, bytes], entry: dict, *, fuzzy: bool) -> None:
    msgid: str = entry["msgid"]
    translations: dict[int, str] = entry.get("msgstr", {})
    is_header = msgid == ""
    if fuzzy and not is_header:
        return
    values = [translations[index] for index in sorted(translations)]
    if not is_header and not any(values):
        return
    if is_header:
        # GNU msgfmt drops the template creation date from the compiled header.
        values = [
            "".join(
                line
                for line in values[0].splitlines(keepends=True)
                if not line.startswith("POT-Creation-Date:")
            )
        ]
    key = msgid
    if "msgid_plural" in entry:
        key = f"{msgid}\0{entry['msgid_plural']}"
    if "msgctxt" in entry:
        key = f"{entry['msgctxt']}\x04{key}"
    messages[key.encode("utf-8")] = "\0".join(values).encode("utf-8")


def _unquote(value: str) -> str:
    return ast.literal_eval(value)


def build_mo(messages: dict[bytes, bytes]) -> bytes:
    """Serialize catalog entries in the GNU `.mo` format (little endian)."""

    keys = sorted(messages)
    ids = b""
    strs = b""
    offsets: list[tuple[int, int, int, int]] = []
    for key in keys:
        value = messages[key]
        offsets.append((len(ids), len(key), len(strs), len(value)))
        ids += key + b"\0"
        strs += value + b"\0"
    count = len(keys)
    key_table_start = 7 * 4
    value_table_start = key_table_start + count * 8
    ids_start = value_table_start + count * 8
    strs_start = ids_start + len(ids)
    key_table: list[int] = []
    value_table: list[int] = []
    for id_offset, id_length, str_offset, str_length in offsets:
        key_table += [id_length, ids_start + id_offset]
        value_table += [str_length, strs_start + str_offset]
    header = struct.pack(
        "Iiiiiii",
        MO_MAGIC,
        0,
        count,
        key_table_start,
        value_table_start,
        0,
        0,
    )
    return (
        header
        + struct.pack(f"{len(key_table)}i", *key_table)
        + struct.pack(f"{len(value_table)}i", *value_table)
        + ids
        + strs
    )


def compile_catalog(po_path: Path, mo_path: Path) -> None:
    mo_path.write_bytes(build_mo(parse_po(po_path.read_text(encoding="utf-8"))))


def compile_stale_catalogs(locale_root: Path) -> list[Path]:
    """Compile every `.po` whose `.mo` is missing or older; return the written paths."""

    written: list[Path] = []
    for po_path in sorted(locale_root.glob("*/LC_MESSAGES/*.po")):
        mo_path = po_path.with_suffix(".mo")
        if mo_path.exists() and mo_path.stat().st_mtime >= po_path.stat().st_mtime:
            continue
        compile_catalog(po_path, mo_path)
        written.append(mo_path)
    return written
