#!/usr/bin/env bash
# image-gen installer for Claude Code — run on every machine where you want the skill.
#
#   git clone <your-repo> ~/.claude/skills/image-gen && ~/.claude/skills/image-gen/install.sh
#
# Non-interactive (key from your password manager / env):
#   IMAGEGEN_API_KEY=sk-... ~/.claude/skills/image-gen/install.sh
#
# Flags:  --no-settings   don't touch ~/.claude/settings.json
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET="$HOME/.claude/skills/image-gen"
CLI="$TARGET/scripts/imagegen.py"
CONF_DIR="$HOME/.config/imagegen"
CONF="$CONF_DIR/config.json"
TOUCH_SETTINGS=1
for a in "$@"; do [ "$a" = "--no-settings" ] && TOUCH_SETTINGS=0; done

command -v python3 >/dev/null || { echo "python3 not found (macOS: xcode-select --install)"; exit 1; }

# 1. Put the skill where Claude Code looks for it
if [ "$SRC" != "$TARGET" ]; then
  mkdir -p "$HOME/.claude/skills"
  if [ -e "$TARGET" ] && [ ! -L "$TARGET" ]; then
    echo "!! $TARGET already exists and is not a symlink — remove it or clone straight into it."; exit 1
  fi
  ln -sfn "$SRC" "$TARGET"
  echo "✓ linked $TARGET -> $SRC"
else
  echo "✓ skill is at $TARGET"
fi
chmod +x "$SRC/scripts/imagegen.py"

# 2. API key (stored only on this machine, chmod 600 — never in git)
mkdir -p "$CONF_DIR"; chmod 700 "$CONF_DIR"
if [ -n "${IMAGEGEN_API_KEY:-}" ]; then
  ( umask 077; python3 - "$CONF" <<'EOF'
import json, os, sys
p = sys.argv[1]
cfg = json.load(open(p)) if os.path.exists(p) else {}
cfg["api_key"] = os.environ["IMAGEGEN_API_KEY"]
json.dump(cfg, open(p, "w"), indent=2)
EOF
  )
  chmod 600 "$CONF"
  echo "✓ API key saved to $CONF"
elif python3 -c "import json,sys; sys.exit(0 if json.load(open('$CONF')).get('api_key','').strip() not in ('','PASTE_API_KEY_HERE') else 1)" 2>/dev/null; then
  echo "✓ API key already configured"
else
  echo "→ Enter your API key (base URL / model defaults come from defaults.json — just press Enter):"
  python3 "$CLI" setup
fi

# 3. Permissions: run the CLI without prompts, forbid Claude from reading the key file
if [ "$TOUCH_SETTINGS" = 1 ]; then
  python3 - <<'EOF'
import json, os, shutil, time
p = os.path.expanduser("~/.claude/settings.json")
d = {}
if os.path.exists(p):
    shutil.copy2(p, p + ".bak-imagegen-" + time.strftime("%Y%m%d%H%M%S"))
    d = json.load(open(p))
perm = d.setdefault("permissions", {})
cli = "python3 ~/.claude/skills/image-gen/scripts/imagegen.py"
want_allow = ["Bash(%s %s:*)" % (cli, c) for c in ("generate", "edit", "check")]
want_deny = ["Read(~/.config/imagegen/**)"]
for key, rules in (("allow", want_allow), ("deny", want_deny)):
    lst = perm.setdefault(key, [])
    for r in rules:
        if r not in lst:
            lst.append(r)
with open(p, "w") as f:
    json.dump(d, f, indent=2, ensure_ascii=False); f.write("\n")
print("✓ permissions added to ~/.claude/settings.json (backup saved next to it)")
EOF
fi

# 4. Smoke test (free: only lists models)
echo "→ checking connection…"
python3 "$CLI" check
echo "Done. Restart Claude Code / open a new session so it picks up the skill and permissions."
