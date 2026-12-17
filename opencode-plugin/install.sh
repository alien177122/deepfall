#!/usr/bin/env bash
# Install the deepfall plugin into the user's OpenCode config.
#
#   ./install.sh [--mode guide|background|drive|dry-run]
#
# Symlinks this directory to ~/.config/opencode/plugins/deepfall and registers
# it in ~/.config/opencode/opencode.json (a timestamped backup is written first).
# OpenCode reloads config live; no restart is needed.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT="$(cd "$HERE/.." && pwd)"
CONFIG_DIR="${OPENCODE_CONFIG_DIR:-$HOME/.config/opencode}"
PLUGINS_DIR="$CONFIG_DIR/plugins"
TARGET="$PLUGINS_DIR/deepfall"
CONFIG="$CONFIG_DIR/opencode.json"
MODE="guide"

while [ $# -gt 0 ]; do
  case "$1" in
    --mode)
      MODE="${2:-}"
      shift 2
      ;;
    --mode=*)
      MODE="${1#--mode=}"
      shift
      ;;
    -h|--help)
      sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      echo "unknown option: $1" >&2
      exit 2
      ;;
  esac
done

case "$MODE" in
  guide|background|drive|dry-run) ;;
  *)
    echo "unknown mode: $MODE (use guide | background | drive | dry-run)" >&2
    exit 2
    ;;
esac

mkdir -p "$PLUGINS_DIR"

if [ -L "$TARGET" ]; then
  ln -sfn "$HERE" "$TARGET"
elif [ -e "$TARGET" ]; then
  echo "error: $TARGET exists and is not a symlink; move it away and rerun." >&2
  exit 1
else
  ln -s "$HERE" "$TARGET"
fi

if [ ! -f "$CONFIG" ]; then
  printf '{\n  "$schema": "https://opencode.ai/config.json",\n  "plugins": []\n}\n' > "$CONFIG"
fi

BACKUP="$CONFIG.bak.$(date +%Y%m%d-%H%M%S)"
cp "$CONFIG" "$BACKUP"

python3 - "$CONFIG" "$TARGET" "$PROJECT" "$MODE" <<'PY'
import json
import os
import sys

config_path, target, project, mode = sys.argv[1:5]
with open(config_path, encoding="utf-8") as fh:
    try:
        cfg = json.load(fh)
    except json.JSONDecodeError as exc:
        sys.exit(f"error: {config_path} is not plain JSON ({exc}); add the plugin entry by hand.")

plugins = cfg.get("plugins")
if plugins is None:
    plugins = []
    cfg["plugins"] = plugins
if not isinstance(plugins, list):
    sys.exit(f"error: 'plugins' in {config_path} is not a list")

replaced = False
for i, item in enumerate(plugins):
    if item == target or (isinstance(item, dict) and item.get("package") == target):
        options = dict(item.get("options") or {}) if isinstance(item, dict) else {}
        options["project"] = project
        options.setdefault("mode", mode)
        plugins[i] = {"package": target, "options": options}
        replaced = True
        break
if not replaced:
    plugins.append({"package": target, "options": {"project": project, "mode": mode}})

tmp = config_path + ".tmp"
with open(tmp, "w", encoding="utf-8") as fh:
    json.dump(cfg, fh, ensure_ascii=False, indent=2)
    fh.write("\n")
os.replace(tmp, config_path)
PY

echo "deepfall plugin installed:"
echo "  symlink: $TARGET -> $HERE"
echo "  config:  $CONFIG (backup: $BACKUP)"
echo "  project: $PROJECT (default mode: $MODE)"
echo "OpenCode picks it up live: try /deepfall doctor or ask the agent to use the deepfall tool."
