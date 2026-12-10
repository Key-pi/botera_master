#!/usr/bin/env bash
# PostToolUse: lint the Python file Claude just edited with the project's ruff config.
# Uses the local virtualenv (.venv) and does nothing when it is missing, so the hook is safe
# on machines and containers without one. Exit 2 shows ruff's findings to Claude.

input=$(cat)
root="${CLAUDE_PROJECT_DIR:-.}"

py=""
for candidate in "$root/.venv/Scripts/python.exe" "$root/.venv/bin/python"; do
  if [ -x "$candidate" ]; then
    py="$candidate"
    break
  fi
done
[ -z "$py" ] && exit 0

file=$(printf '%s' "$input" | "$py" -c \
  'import json, sys; print(json.load(sys.stdin).get("tool_input", {}).get("file_path", ""))' \
  2>/dev/null)

case "$file" in
  *.py) ;;
  *) exit 0 ;;
esac
[ -f "$file" ] || exit 0

if ! out=$("$py" -m ruff check --quiet --force-exclude "$file" 2>&1); then
  echo "ruff found problems in $file (fix them before moving on):" >&2
  printf '%s\n' "$out" >&2
  exit 2
fi

exit 0
