#!/usr/bin/env python3
"""Scrape public MTProto proxies, probe concurrently, emit ultra-clean JSON.

Output shape: [{"host": "...", "port": 443, "secret": "ee..."}, ...]
Prefer ee secrets; drop dead/slow (> max_ms). Never invents secrets.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import re
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Iterable
from urllib.parse import parse_qs, unquote, urlparse

ROOT = Path(__file__).resolve().parent
DEFAULT_SOURCES = ROOT / "sources.txt"
DEFAULT_LIMIT = 280
DEFAULT_MAX_MS = 1500
DEFAULT_WORKERS = 128
FETCH_TIMEOUT = 20
UA = "iraqtele-proxy-collector/1.0 (+tarn-buffer)"

TG_RE = re.compile(
    r"(?:tg://proxy|https?://t\.me/proxy)\?([^\s\"'<>]+)",
    re.I,
)
HOST_PORT_SECRET = re.compile(
    r"(?P<host>[A-Za-z0-9.-]+):(?P<port>\d{2,5}):(?P<secret>[A-Fa-f0-9]{32,})",
)
JSON_OBJ = re.compile(
    r"\{[^{}]*\"(?:host|server)\"[^{}]*\}",
    re.I,
)


def load_sources(path: Path) -> list[str]:
    urls: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            urls.append(line)
    return urls


def fetch(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT) as resp:
        raw = resp.read(8_000_000)
    return raw.decode("utf-8", errors="replace")


def normalize_secret(secret: str) -> str:
    s = unquote(secret.strip())
    if s.startswith("ee") or s.startswith("dd") or s.startswith("7"):
        return s
    # url-safe base64 → keep as-is if already hex-ish; strip whitespace
    return s.replace(" ", "")


def domain_from_ee(secret: str) -> str | None:
    s = secret.lower()
    if not s.startswith("ee") or len(s) <= 34:
        return None
    hex_domain = s[34:]
    chars: list[str] = []
    for i in range(0, len(hex_domain) - 1, 2):
        try:
            v = int(hex_domain[i : i + 2], 16)
        except ValueError:
            break
        if v == 0 or not (32 <= v <= 126):
            break
        chars.append(chr(v))
    dom = "".join(chars).strip().lower()
    return dom or None


def add_proxy(
    bag: dict[tuple[str, int, str], dict],
    host: str,
    port: int | str,
    secret: str,
) -> None:
    host = (host or "").strip().lower().rstrip(".")
    secret = normalize_secret(secret or "")
    try:
        port_i = int(port)
    except (TypeError, ValueError):
        return
    if not host or not secret or not (1 <= port_i <= 65535):
        return
    if any(c.isspace() for c in host) or "/" in host:
        return
    key = (host, port_i, secret)
    bag[key] = {"host": host, "port": port_i, "secret": secret}


def parse_query_proxy(qs: str, bag: dict) -> None:
    q = parse_qs(qs, keep_blank_values=False)
    server = (q.get("server") or q.get("host") or [""])[0]
    port = (q.get("port") or ["443"])[0]
    secret = (q.get("secret") or [""])[0]
    add_proxy(bag, server, port, secret)


def parse_text(text: str, bag: dict) -> None:
    for m in TG_RE.finditer(text):
        parse_query_proxy(m.group(1), bag)
    for m in HOST_PORT_SECRET.finditer(text):
        add_proxy(bag, m.group("host"), m.group("port"), m.group("secret"))
    # JSON arrays / objects
    stripped = text.strip()
    if stripped.startswith("[") or stripped.startswith("{"):
        try:
            data = json.loads(stripped)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict):
                    add_proxy(
                        bag,
                        item.get("host") or item.get("server") or "",
                        item.get("port") or 443,
                        item.get("secret") or "",
                    )
                elif isinstance(item, str):
                    parse_text(item, bag)
        elif isinstance(data, dict):
            items = data.get("proxies") or data.get("data") or data.get("list")
            if isinstance(items, list):
                parse_text(json.dumps(items), bag)
            else:
                add_proxy(
                    bag,
                    data.get("host") or data.get("server") or "",
                    data.get("port") or 443,
                    data.get("secret") or "",
                )
    for m in JSON_OBJ.finditer(text):
        try:
            obj = json.loads(m.group(0))
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            add_proxy(
                bag,
                obj.get("host") or obj.get("server") or "",
                obj.get("port") or 443,
                obj.get("secret") or "",
            )


def scrape(urls: Iterable[str]) -> list[dict]:
    bag: dict[tuple[str, int, str], dict] = {}
    for url in urls:
        try:
            body = fetch(url)
            parse_text(body, bag)
            print(f"source ok {url} (+{len(bag)} unique)", file=sys.stderr)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
            print(f"source fail {url}: {e}", file=sys.stderr)
    return list(bag.values())


def probe(entry: dict, max_ms: int) -> tuple[dict, float] | None:
    host = entry["host"]
    port = int(entry["port"])
    secret = entry["secret"]
    timeout = max_ms / 1000.0
    start = time.monotonic()
    try:
        sock = socket.create_connection((host, port), timeout=timeout)
        sock.settimeout(timeout)
        try:
            if secret.lower().startswith("ee"):
                ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
                sni = domain_from_ee(secret) or host
                ssock = ctx.wrap_socket(sock, server_hostname=sni)
                try:
                    # Handshake alone is the Fake-TLS liveness check.
                    _ = ssock.version()
                finally:
                    ssock.close()
            else:
                # dd / plain: TCP accept is enough for collector ranking.
                sock.close()
        except OSError:
            try:
                sock.close()
            except OSError:
                pass
            return None
    except OSError:
        return None
    ms = (time.monotonic() - start) * 1000.0
    if ms > max_ms:
        return None
    return entry, ms


def rank(live: list[tuple[dict, float]], limit: int) -> list[dict]:
    def key(item: tuple[dict, float]) -> tuple[int, float]:
        entry, ms = item
        ee = 0 if str(entry["secret"]).lower().startswith("ee") else 1
        return ee, ms

    live.sort(key=key)
    out: list[dict] = []
    seen: set[tuple[str, int]] = set()
    for entry, _ms in live:
        hp = (entry["host"], int(entry["port"]))
        if hp in seen:
            continue
        seen.add(hp)
        out.append(
            {
                "host": entry["host"],
                "port": int(entry["port"]),
                "secret": entry["secret"],
            }
        )
        if len(out) >= limit:
            break
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--sources", type=Path, default=DEFAULT_SOURCES)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    ap.add_argument("--max-ms", type=int, default=DEFAULT_MAX_MS)
    ap.add_argument("--workers", type=int, default=DEFAULT_WORKERS)
    args = ap.parse_args()

    if args.limit < 250:
        # Allow smaller limits for local dry runs; CI uses 250–300.
        pass
    limit = max(1, min(args.limit, 300))

    urls = load_sources(args.sources)
    candidates = scrape(urls)
    print(f"candidates={len(candidates)}", file=sys.stderr)

    live: list[tuple[dict, float]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(8, args.workers)) as pool:
        futs = [pool.submit(probe, e, args.max_ms) for e in candidates]
        for fut in concurrent.futures.as_completed(futs):
            try:
                got = fut.result()
            except Exception:
                continue
            if got:
                live.append(got)

    print(f"live={len(live)} max_ms={args.max_ms}", file=sys.stderr)
    cleaned = rank(live, limit)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(cleaned, ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    ee_n = sum(1 for e in cleaned if str(e["secret"]).lower().startswith("ee"))
    print(f"wrote {args.out} count={len(cleaned)} ee={ee_n}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
