#!/usr/bin/env bash
# PreToolUse guard: block a tool call whose input contains something that looks like a real
# Telegram bot token (AGENTS.md: raw tokens never go into commands, files, logs, or docs).
#
# Test fixtures use a fake token whose secret part starts with the plain alphabet
# "ABCDEFGHIJKLMNOPQRSTUVWXYZ..." (see VALID_TOKEN in tests/); those are allowed.
# Needs only bash and grep, so it works in Git Bash on Windows and in Linux containers.

input=$(cat)

suspects=$(printf '%s' "$input" \
  | grep -Eo '[0-9]{8,10}:[A-Za-z0-9_-]{35}' \
  | grep -v 'ABCDEFGHIJKLMNOPQRSTUVWXYZ' || true)

if [ -n "$suspects" ]; then
  echo "Blocked: the tool input contains what looks like a raw Telegram bot token." >&2
  echo "Never put a real token in commands, files, logs, or docs. Enter it only in the" >&2
  echo "admin 'New bot token' field so it is encrypted. Use the fake VALID_TOKEN in tests." >&2
  exit 2
fi

exit 0
