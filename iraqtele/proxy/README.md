# IRAQTELE proxy collector

Builds a compact public MTProto list for AutoConnect. Live list is **not** committed to `main` (avoids history bloat).

## Output

Ultra-clean JSON array only:

```json
[{"host":"example.com","port":443,"secret":"ee…"}]
```

No tags, users, passwords, or latency fields. Prefer `ee` (Fake-TLS) secrets. Keep ~250–300 fastest live proxies (RTT ≤ 1500 ms).

## Live URL (orphan branch)

Force-pushed single-commit branch `iraqtele-proxies`:

- `https://raw.githubusercontent.com/DRummandev/tarn-buffer/iraqtele-proxies/proxies.json`
- `https://cdn.jsdelivr.net/gh/DRummandev/tarn-buffer@iraqtele-proxies/proxies.json`

Point Firebase RC `iraqtele_proxy_list_url` at one of these (allowlisted hosts).

## Local run

```bash
python3 iraqtele/proxy/collect.py --out /tmp/proxies.json
python3 iraqtele/proxy/collect.py --out /tmp/proxies.json --limit 50 --workers 64
```

Sources are public raw lists (see `sources.txt`). Secrets are scraped, never invented.

## CI

`.github/workflows/iraqtele-proxy-collector.yml` — cron every 15 minutes + `workflow_dispatch`. Publishes via orphan-branch force-push.
