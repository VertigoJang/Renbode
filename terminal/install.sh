#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-only
# Puts the terminal version of Renbode on this computer as the commands `renbode` and `Renbode`.
#
#   sh install.sh [user@address ...]  the SSH address(es) of the Renbode server, tried in this order;
#                                     they replace the addresses remembered before
#
# It writes two files into ~/.local/bin and, when an address is given, ~/.config/renbode/tui.json.
# When ~/.local/bin is not on the command path it adds one line to the shell's start file.
# Remove everything again with:  sh install.sh --remove
set -eu

ref=${RENBODE_REF:-main}
bin="$HOME/.local/bin"
mark="# added by the Renbode installer"

if [ "${1:-}" = "--remove" ]; then
  rm -f "$bin/renbode" "$bin/Renbode"
  rm -rf "${XDG_CONFIG_HOME:-$HOME/.config}/renbode" "${XDG_CACHE_HOME:-$HOME/.cache}/renbode"
  for file in "$HOME/.bashrc" "$HOME/.zshrc"; do
    if [ -f "$file" ] && grep -qF "$mark" "$file"; then
      grep -vF "$mark" "$file" > "$file.renbode-tmp" && cat "$file.renbode-tmp" > "$file" && rm -f "$file.renbode-tmp"
      echo "removed the path line from $file"
    fi
  done
  echo "Renbode removed."
  exit 0
fi

command -v python3 >/dev/null || { echo "python3 is needed" >&2; exit 1; }
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' || { echo "python3 3.10 or newer is needed" >&2; exit 1; }
command -v curl >/dev/null || { echo "curl is needed" >&2; exit 1; }

mkdir -p "$bin"
curl -fsSL "https://raw.githubusercontent.com/VertigoJang/Renbode/$ref/terminal/renbode_tui.py" -o "$bin/renbode.new"
python3 -c 'import ast, sys; ast.parse(open(sys.argv[1], encoding="utf-8").read())' "$bin/renbode.new" 2>/dev/null \
  || { rm -f "$bin/renbode.new"; echo "the download is not a Python program; nothing was changed" >&2; exit 1; }
chmod +x "$bin/renbode.new"
mv "$bin/renbode.new" "$bin/renbode"
ln -sf renbode "$bin/Renbode"
echo "installed: $bin/renbode and $bin/Renbode ($("$bin/renbode" --version))"

case ":$PATH:" in
  *":$bin:"*) ;;
  *)
    case "${SHELL:-}" in
      */zsh) start="$HOME/.zshrc" ;;
      *) start="$HOME/.bashrc" ;;
    esac
    if ! grep -qF "$mark" "$start" 2>/dev/null; then
      printf '\nexport PATH="$HOME/.local/bin:$PATH" %s\n' "$mark" >> "$start"
      echo "$bin was not on the command path: one line was added to $start. Open a new terminal for it to take effect."
    fi
    ;;
esac

if [ $# -gt 0 ]; then
  mkdir -p "${XDG_CONFIG_HOME:-$HOME/.config}/renbode"
  python3 - "$@" <<'PY'
import json, os, re, sys
from pathlib import Path
names = list(dict.fromkeys(sys.argv[1:]))
for name in names:
    if not re.match(r"^[A-Za-z0-9_][A-Za-z0-9._@:\[\]-]*$", name):
        sys.exit(f"not an SSH address: {name}")
path = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "renbode" / "tui.json"
try:
    config = json.loads(path.read_text(encoding="utf-8"))
except (OSError, ValueError):
    config = {}
# The addresses given are the whole list from now on, tried in this order.
config["servers"] = names
path.write_text(json.dumps(config, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
print("server remembered:", ", ".join(names))
PY
fi
echo "Start it with:  renbode"
