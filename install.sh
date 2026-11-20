#!/usr/bin/env bash
# image-gen installer for Claude Code — run on every machine where you want the skill.
#
#   git clone <your-repo> ~/.claude/skills/image-gen && ~/.claude/skills/image-gen/install.sh
#
# Non-interactive (key from your password manager / env):
#   IMAGEGEN_API_KEY_APITHAT=sk-... IMAGEGEN_API_KEY_XPIKI=sk-... ~/.claude/skills/image-gen/install.sh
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

# 2. API keys, one per provider in defaults.json (stored only on this machine, chmod 600 — never in git)
#    From env:  IMAGEGEN_API_KEY_<PROVIDER>=sk-...  (IMAGEGEN_API_KEY = key of the default provider)
mkdir -p "$CONF_DIR"; chmod 700 "$CONF_DIR"
MISSING=$( umask 077; python3 - "$CONF" "$SRC/defaults.json" <<'EOF'
import json, os, sys
conf, defaults = sys.argv[1], json.load(open(sys.argv[2]))
c = json.load(open(conf)) if os.path.exists(conf) else {}
keys = c.setdefault("keys", {})
if c.get("api_key"):                                   # legacy flat key
    keys.setdefault(defaults.get("default_provider", "default"), c.pop("api_key"))
for k in ("base_url", "model", "default_size", "extra"):
    c.pop(k, None)
saved, missing = [], []
for name in defaults.get("providers", {}):
    env = os.environ.get("IMAGEGEN_API_KEY_" + name.upper().replace("-", "_")) or \
          (os.environ.get("IMAGEGEN_API_KEY") if name == defaults.get("default_provider") else None)
    if env:
        keys[name] = env; saved.append(name)
    elif not keys.get(name):
        missing.append(name)
json.dump(c, open(conf, "w"), indent=2); os.chmod(conf, 0o600)
for n in saved:
    print("✓ key saved for %s" % n, file=sys.stderr)
print(" ".join(missing))
EOF
)
for p in $MISSING; do
  if [ -t 0 ]; then
    echo "→ No key yet for provider '$p' (press Enter to skip it):"
    python3 "$CLI" setup --provider "$p"
  else
    echo "!! no key for provider '$p' — set IMAGEGEN_API_KEY_$(echo "$p" | tr 'a-z-' 'A-Z_') or run: python3 $CLI setup --provider $p"
  fi
done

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
want_allow = ["Bash(%s %s:*)" % (cli, c) for c in ("generate", "edit", "check", "task")]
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
