#!/usr/bin/env bash
# Publish iraqtele hub layout to tarn-buffer and print Firebase RC values.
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
import json, sys
path = sys.argv[1]
with open(path, encoding="utf-8") as f:
    data = json.load(f)
if not isinstance(data, dict):
    raise SystemExit(f"{path}: top-level object required")
ok = False
if "card" in data or "iraqtele_cards" in data:
    ok = True
screens = data.get("screens")
if screens is not None:
    if isinstance(screens, list):
        raise SystemExit(
            f"{path}: 'screens' must be a JSON object map (id → screen), not an array"
        )
    if not isinstance(screens, dict):
        raise SystemExit(f"{path}: 'screens' must be a JSON object map")
    if screens:
        ok = True
if not ok:
    raise SystemExit(
        f"{path}: need top-level 'card', 'iraqtele_cards', or non-empty 'screens' object map"
    )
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
    die "nothing to publish (layout/version unchanged after bump?)"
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

Set both RC keys, then cold-start the app (or bump version again after the next layout edit).
EOF
