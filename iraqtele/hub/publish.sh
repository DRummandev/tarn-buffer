#!/usr/bin/env bash
# Publish iraqtele hub layout (iraqtele_hub_native_v1) to tarn-buffer and print Firebase RC values.
# Usage: ./iraqtele/hub/publish.sh [--dry-run]
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
HUB="$ROOT/iraqtele/hub"
LAYOUT="$HUB/layout.json"
VERSION_FILE="$HUB/version.json"
DRY=0
[[ "${1:-}" == "--dry-run" ]] && DRY=1

die() { echo "error: $*" >&2; exit 1; }

command -v git >/dev/null || die "git required"
command -v python3 >/dev/null || die "python3 required"
[[ -f "$LAYOUT" ]] || die "missing $LAYOUT"
[[ -f "$VERSION_FILE" ]] || die "missing $VERSION_FILE"

python3 - "$LAYOUT" <<'PY'
import json, sys, urllib.parse
path = sys.argv[1]
with open(path, encoding="utf-8") as f:
    data = json.load(f)
if not isinstance(data, dict):
    raise SystemExit(f"{path}: top-level object required")
if data.get("schema") != "iraqtele_hub_native_v1":
    raise SystemExit(f"{path}: schema must be 'iraqtele_hub_native_v1'")
cards = data.get("cards")
if not isinstance(cards, list) or not (1 <= len(cards) <= 40):
    raise SystemExit(f"{path}: 'cards' must be a list with 1..40 items")
for i, c in enumerate(cards):
    if not isinstance(c, dict) or not str(c.get("title", "")).strip():
        raise SystemExit(f"{path}: card[{i}] missing non-empty title")
    action = c.get("action", "open_url")
    if action == "pomodoro":
        continue
    if action != "open_url":
        raise SystemExit(f"{path}: card[{i}] unsupported action {action!r}")
    url = str(c.get("url", "")).strip()
    u = urllib.parse.urlparse(url)
    if u.scheme != "https" or not u.hostname or u.username or u.password:
        raise SystemExit(f"{path}: card[{i}] invalid https url {url!r}")
print(f"OK: {len(cards)} valid native v1 cards")
PY

VER="$(python3 -c "import json; print(int(json.load(open('$VERSION_FILE'))['version']))")"
NEW=$((VER + 1))

if [[ "$DRY" -eq 1 ]]; then
  SHA="$(git -C "$ROOT" rev-parse HEAD)"
  echo "dry-run: would bump version $VER -> $NEW (no write)"
else
  python3 -c "import json; json.dump({'version': $NEW}, open('$VERSION_FILE','w'), separators=(',',':')); open('$VERSION_FILE','a').write('\n')"
  cd "$ROOT"
  git add iraqtele/hub/layout.json iraqtele/hub/version.json
  if git diff --cached --quiet; then
    die "nothing to publish (layout/version unchanged)"
  fi
  git commit -m "iraqtele hub: publish layout v${NEW}"
  git push origin HEAD
  SHA="$(git rev-parse HEAD)"
  VER="$NEW"
fi

RAW="https://raw.githubusercontent.com/DRummandev/tarn-buffer/${SHA}/iraqtele/hub/layout.json"
CDN="https://cdn.jsdelivr.net/gh/DRummandev/tarn-buffer@${SHA}/iraqtele/hub/layout.json"

cat <<EOF

Hub publish ready
  version (iraqtele_hub_version): ${VER}
  layout  (iraqtele_hub_layout_url):
    ${RAW}
    ${CDN}
EOF
