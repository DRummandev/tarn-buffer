# IRAQTELE hub content

Remote DivKit / multi-screen layout for مكتبتي. App loads via Firebase Remote Config only (commit-pinned URL + version bump). No hard-coded URL in the APK.

## Files

| File | Role |
| --- | --- |
| `layout.json` | Hub JSON — `card`, `iraqtele_cards`, and/or multi-screen `screens` (object map, not array) |
| `version.json` | Monotonic `{ "version": N }` — bump on every publish |
| `publish.sh` | Validate, bump version, commit/push, print RC values |

## Publish

From repo root (or this directory):

```bash
./iraqtele/hub/publish.sh          # bump + commit + push
./iraqtele/hub/publish.sh --dry-run  # print URLs only, no git write
```

Requires `git` push access to `DRummandev/tarn-buffer`. Script never invents layout content — edit `layout.json` first.

## Firebase Remote Config (after push)

Set both keys so the app downloads once:

1. `iraqtele_hub_version` = the printed version (string)
2. `iraqtele_hub_layout_url` = one of the printed commit-pinned URLs

Allowlist (app-enforced):

- `https://raw.githubusercontent.com/DRummandev/tarn-buffer/<sha>/iraqtele/…`
- `https://cdn.jsdelivr.net/gh/DRummandev/tarn-buffer@<sha>/iraqtele/…`

`<sha>` = 7–40 hex. Branch names like `main` are rejected.

Optional: purge jsDelivr after publish:

```bash
curl -sS "https://purge.jsdelivr.net/gh/DRummandev/tarn-buffer@<sha>/iraqtele/hub/layout.json"
```
