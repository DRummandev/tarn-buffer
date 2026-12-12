# IRAQTELE proxy collector

Builds a compact public MTProto list for AutoConnect. Live list is **not** committed to `main` (avoids history bloat).

## Output

Ultra-clean JSON array only:

```json
[{"host":"example.com","port":443,"secret":"ee…"}]
```

No tags, users, passwords, or latency fields. **Fake-TLS `ee` only** (`dd` / plain dropped — never validated; often fake HTTP 400). Keep ~250–300 fastest live proxies (verified RTT ≤ 1500 ms).

## Pipeline

1. Reload active list from orphan branch `iraqtele-proxies` (merge + dedupe).
2. Scrape public raw lists + `t.me/s/…` channel previews (`sources.txt`).
3. Concurrent probe: **Fake-TLS HMAC** for `ee` only (not TCP-only).
4. Cap 250–300; refuse publish if fewer than 5 live (keep previous `proxies.json`).
5. Publish via 1-commit force-push to `iraqtele-proxies` (`proxies.json` + `meta.json`).
6. Optional silent FCM (secret `FCM_SERVICE_ACCOUNT_JSON`): data-only HTTP v1 to topic `iraqtele_proxies` with `type=iraqtele_proxies_refresh` + `ts`. Throttle via `meta.json` — push only if at least 3h since last FCM or more than 30% set change. Missing secret = log skip, no fail.

## Live URL

- `https://raw.githubusercontent.com/DRummandev/tarn-buffer/iraqtele-proxies/proxies.json`
- `https://cdn.jsdelivr.net/gh/DRummandev/tarn-buffer@iraqtele-proxies/proxies.json`

Point Firebase RC `iraqtele_proxy_list_url` at one of these.

## Local run

```bash
pip install 'cryptography>=42,<47'   # FCM JWT (collector Fake-TLS is stdlib)
python3 iraqtele/proxy/collect.py --out /tmp/proxies.json --limit 20
```

Secrets are scraped, never invented.

## CI

`.github/workflows/iraqtele-proxy-collector.yml` — cron `*/15 * * * *` + `workflow_dispatch`; `cancel-in-progress: false`. Publish step sets `GITHUB_TOKEN` in `env` (`set -u`). Post-publish FCM uses `$GITHUB_WORKSPACE/iraqtele/proxy/publish_orphan.py` (absolute) so cwd after orphan `git` work stays correct.
