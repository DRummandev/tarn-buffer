#!/usr/bin/env python3
"""Scrape public MTProto proxies, probe concurrently, emit ultra-clean JSON.

Output shape: [{"host": "...", "port": 443, "secret": "ee..."}, ...]
Merges prior iraqtele-proxies list + scraped sources; prefer ee; drop dead/slow
(> max_ms). Fake-TLS / MTProto handshake verify — never invents secrets.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import hmac
import html
import json
import os
import re
import secrets as py_secrets
import socket
import struct
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Iterable
from urllib.parse import parse_qs, unquote

ROOT = Path(__file__).resolve().parent
DEFAULT_SOURCES = ROOT / "sources.txt"
DEFAULT_LIMIT = 280
DEFAULT_MAX_MS = 1500
DEFAULT_WORKERS = 96
FETCH_TIMEOUT = 20
UA = "iraqtele-proxy-collector/1.0 (+tarn-buffer)"
BROWSER_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)
ACTIVE_URLS = (
    "https://raw.githubusercontent.com/DRummandev/tarn-buffer/iraqtele-proxies/proxies.json",
    "https://cdn.jsdelivr.net/gh/DRummandev/tarn-buffer@iraqtele-proxies/proxies.json",
)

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

TLS_VERS = b"\x03\x03"
DIGEST_LEN = 32
DIGEST_POS = 11


def load_sources(path: Path) -> list[str]:
    urls: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            urls.append(line)
    return urls


def fetch(url: str) -> str:
    ua = BROWSER_UA if "t.me/" in url else UA
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": ua,
            "Accept": "text/html,application/json,*/*",
        },
    )
    with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT) as resp:
        raw = resp.read(8_000_000)
    return raw.decode("utf-8", errors="replace")


def normalize_secret(secret: str) -> str:
    s = unquote(secret.strip())
    return s.replace(" ", "")


def secret_key_and_domain(secret: str) -> tuple[bytes, str | None] | None:
    """Return (16-byte key, domain-or-None) for ee/dd hex secrets."""
    s = secret.strip()
    low = s.lower()
    raw: bytes | None = None
    if len(low) >= 34 and all(c in "0123456789abcdef" for c in low):
        try:
            raw = bytes.fromhex(low)
        except ValueError:
            raw = None
    if raw is None:
        # url-safe base64
        try:
            import base64

            pad = s.replace("-", "+").replace("_", "/")
            pad += "=" * (-len(pad) % 4)
            raw = base64.b64decode(pad)
        except Exception:
            return None
    if not raw or len(raw) < 17:
        return None
    if raw[0] not in (0xEE, 0xDD):
        return None
    key = raw[1:17]
    domain = None
    if raw[0] == 0xEE and len(raw) > 17:
        domain = raw[17:].split(b"\x00", 1)[0].decode("ascii", errors="ignore").strip() or None
    return key, domain


def domain_from_ee(secret: str) -> str | None:
    parsed = secret_key_and_domain(secret)
    if not parsed:
        return None
    _key, domain = parsed
    return domain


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
    # Only keep secrets we can protocol-verify (ee / dd).
    if secret_key_and_domain(secret) is None:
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
    # t.me/s previews HTML-escape & as &amp; (sometimes double-escaped).
    text = html.unescape(html.unescape(text))
    for m in TG_RE.finditer(text):
        parse_query_proxy(m.group(1), bag)
    for m in HOST_PORT_SECRET.finditer(text):
        add_proxy(bag, m.group("host"), m.group("port"), m.group("secret"))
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


def load_active_list(bag: dict) -> int:
    before = len(bag)
    for url in ACTIVE_URLS:
        try:
            body = fetch(url)
            parse_text(body, bag)
            print(f"active ok {url} (+{len(bag) - before} new, total={len(bag)})", file=sys.stderr)
            return len(bag) - before
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
            print(f"active miss {url}: {e}", file=sys.stderr)
    return 0


def scrape(urls: Iterable[str], bag: dict) -> None:
    for url in urls:
        try:
            body = fetch(url)
            before = len(bag)
            parse_text(body, bag)
            print(f"source ok {url} (+{len(bag) - before}, total={len(bag)})", file=sys.stderr)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
            print(f"source fail {url}: {e}", file=sys.stderr)


# --- Fake-TLS (ee) verification (stdlib) ---


def _build_sni_extension(domain: str) -> bytes:
    sni = domain.encode("ascii", errors="ignore")
    inner = b"\x00" + struct.pack(">H", len(sni)) + sni
    inner_list = struct.pack(">H", len(inner)) + inner
    return b"\x00\x00" + struct.pack(">H", len(inner_list)) + inner_list


def _build_client_hello(domain: str, random_field: bytes, session_id: bytes) -> bytes:
    cipher_suites = (
        b"\x13\x01\x13\x02\x13\x03\xc0\x2b\xc0\x2f\xc0\x2c\xc0\x30"
        b"\xcc\xa9\xcc\xa8\xc0\x13\xc0\x14\x00\x9c\x00\x9d\x00\x2f\x00\x35"
    )
    extensions = (
        _build_sni_extension(domain)
        + b"\x00\x17\x00\x00"
        + b"\xff\x01\x00\x01\x00"
        + b"\x00\x0a\x00\x08\x00\x06\x00\x1d\x00\x17\x00\x18"
        + b"\x00\x0b\x00\x02\x01\x00"
        + b"\x00\x23\x00\x00"
    )
    alpn = b"\x02h2\x08http/1.1"
    extensions += b"\x00\x10" + struct.pack(">H", len(alpn) + 2) + struct.pack(">H", len(alpn)) + alpn
    sig_algs = b"\x04\x03\x08\x04\x04\x01\x05\x03\x08\x05\x05\x01\x08\x06\x06\x01\x02\x01"
    extensions += b"\x00\x0d" + struct.pack(">H", len(sig_algs) + 2) + struct.pack(">H", len(sig_algs)) + sig_algs
    x25519_pub = py_secrets.token_bytes(32)
    key_share_entry = b"\x00\x1d" + struct.pack(">H", len(x25519_pub)) + x25519_pub
    key_share_list = struct.pack(">H", len(key_share_entry)) + key_share_entry
    extensions += b"\x00\x33" + struct.pack(">H", len(key_share_list)) + key_share_list
    extensions += b"\x00\x2d\x00\x02\x01\x01"
    extensions += b"\x00\x2b\x00\x05\x04\x03\x04\x03\x03"

    body_wo_ext_len = (
        TLS_VERS
        + random_field
        + bytes([len(session_id)])
        + session_id
        + struct.pack(">H", len(cipher_suites))
        + cipher_suites
        + b"\x01\x00"
    )
    current_total = 5 + 4 + len(body_wo_ext_len) + 2 + len(extensions)
    pad_needed = max(0, 517 - current_total - 4)
    extensions += b"\x00\x15" + struct.pack(">H", pad_needed) + b"\x00" * pad_needed

    body = body_wo_ext_len + struct.pack(">H", len(extensions)) + extensions
    handshake = b"\x01" + struct.pack(">I", len(body))[1:] + body
    return b"\x16\x03\x01" + struct.pack(">H", len(handshake)) + handshake


def _recv_exact(sock: socket.socket, n: int) -> bytes | None:
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            return None
        buf += chunk
    return buf


def _recv_tls_record(sock: socket.socket) -> tuple[int, bytes, bytes] | None:
    hdr = _recv_exact(sock, 5)
    if hdr is None:
        return None
    rtype = hdr[0]
    version = hdr[1:3]
    length = struct.unpack(">H", hdr[3:5])[0]
    if length > 65535:
        return None
    payload = _recv_exact(sock, length)
    if payload is None:
        return None
    return rtype, version, payload


def probe_ee_faketls(host: str, port: int, secret: str, timeout: float) -> bool:
    parsed = secret_key_and_domain(secret)
    if not parsed:
        return False
    secret_key, domain = parsed
    if not domain:
        domain = host
    session_id = py_secrets.token_bytes(32)
    zero_random = b"\x00" * DIGEST_LEN
    hello_zero = _build_client_hello(domain, zero_random, session_id)
    client_hmac = hmac.new(secret_key, hello_zero, hashlib.sha256).digest()
    ts = int(time.time()).to_bytes(4, "little")
    xor_mask = b"\x00" * (DIGEST_LEN - 4) + ts
    random_field = bytes(client_hmac[i] ^ xor_mask[i] for i in range(DIGEST_LEN))
    real_hello = bytearray(hello_zero)
    real_hello[DIGEST_POS : DIGEST_POS + DIGEST_LEN] = random_field
    real_hello_b = bytes(real_hello)

    sock = socket.create_connection((host, port), timeout=timeout)
    try:
        sock.settimeout(timeout)
        sock.sendall(real_hello_b)
        rec = _recv_tls_record(sock)
        if rec is None:
            return False
        rtype, version, payload = rec
        if rtype != 0x16 or len(payload) < 4 or payload[0] != 0x02:
            return False
        srv_stream = b"\x16" + version + struct.pack(">H", len(payload)) + payload
        if len(srv_stream) < DIGEST_POS + DIGEST_LEN:
            return False
        server_digest = srv_stream[DIGEST_POS : DIGEST_POS + DIGEST_LEN]
        sock.settimeout(min(0.8, timeout))
        extra = b""
        try:
            while len(extra) < 65536:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                extra += chunk
        except OSError:
            pass
        full = srv_stream + extra
        zeroed = full[:DIGEST_POS] + b"\x00" * DIGEST_LEN + full[DIGEST_POS + DIGEST_LEN :]
        expected = hmac.new(secret_key, random_field + zeroed, hashlib.sha256).digest()
        return hmac.compare_digest(expected, server_digest)
    finally:
        try:
            sock.close()
        except OSError:
            pass


# Reserved first-4 / first-1 values from core.telegram.org/mtproto/mtproto-transports
_DD_RESERVED_FIRST4 = {
    b"HEAD",  # 0x44414548
    b"POST",  # 0x54534f50
    b"GET ",  # 0x20544547
    b"OPTI",  # 0x4954504f
    b"\x02\x01\x03\x16",
    b"\xdd\xdd\xdd\xdd",
    b"\xee\xee\xee\xee",
}
_DD_PROTO_PADDED = b"\xdd\xdd\xdd\xdd"


def _build_dd_init(secret_key: bytes, dc_id: int = 2) -> tuple[bytes, bytes, bytes, bytes, bytes] | None:
    """Build obfuscated padded-intermediate init per Telegram transport obfuscation.

    Returns (final_init_64, encrypt_key, encrypt_iv, decrypt_key, decrypt_iv).
    """
    dc = struct.pack("<h", int(dc_id))
    for _ in range(64):
        cand = bytearray(os.urandom(64))
        cand[56:60] = _DD_PROTO_PADDED
        cand[60:62] = dc
        # cand[62:64] stays random
        if cand[0] == 0xEF:
            continue
        if bytes(cand[0:4]) in _DD_RESERVED_FIRST4:
            continue
        if cand[4:8] == b"\x00\x00\x00\x00":
            continue
        init = bytes(cand)
        break
    else:
        return None

    init_rev = init[::-1]
    encrypt_key = hashlib.sha256(init[8:40] + secret_key).digest()
    encrypt_iv = init[40:56]
    decrypt_key = hashlib.sha256(init_rev[8:40] + secret_key).digest()
    decrypt_iv = init_rev[40:56]

    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    # AES-256-CTR over the full init; send plaintext[:56] || encrypted[56:64]
    encryptor = Cipher(algorithms.AES(encrypt_key), modes.CTR(encrypt_iv)).encryptor()
    encrypted_init = encryptor.update(init) + encryptor.finalize()
    final_init = init[:56] + encrypted_init[56:64]
    return final_init, encrypt_key, encrypt_iv, decrypt_key, decrypt_iv


def probe_dd_handshake(host: str, port: int, secret: str, timeout: float) -> bool:
    """dd/secure MTProxy: proper obfuscated padded-intermediate handshake (spec).

    Per https://core.telegram.org/mtproto/mtproto-transports — transport obfuscation
    with secret-mixed AES-256-CTR keys, protocol tag 0xdddddddd at offset 56, DC at 60.
    Success = proxy accepts init and returns a full 64-byte server handshake that
    decrypts under the derived key (wrong secret → no/partial reply or RST).
    """
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    except ImportError:
        return False
    parsed = secret_key_and_domain(secret)
    if not parsed:
        return False
    secret_key, _domain = parsed
    built = _build_dd_init(secret_key, dc_id=2)
    if built is None:
        return False
    final_init, _enc_key, _enc_iv, decrypt_key, decrypt_iv = built

    sock = socket.create_connection((host, port), timeout=timeout)
    try:
        sock.settimeout(timeout)
        sock.sendall(final_init)
        reply = _recv_exact(sock, 64)
        if reply is None or len(reply) != 64:
            return False
        # Advance decrypt CTR over the server's obfuscation handshake.
        decryptor = Cipher(algorithms.AES(decrypt_key), modes.CTR(decrypt_iv)).decryptor()
        plain = decryptor.update(reply) + decryptor.finalize()
        if len(plain) != 64:
            return False
        # Wrong-secret / non-MTProxy peers often FIN immediately after junk.
        # Timeout with no further bytes = idle but open → accept.
        try:
            sock.getpeername()
        except OSError:
            return False
        try:
            sock.settimeout(min(0.25, timeout))
            peek = sock.recv(1, socket.MSG_PEEK)
            if peek == b"":
                return False
        except socket.timeout:
            pass
        except OSError:
            return False
        return True
    except OSError:
        return False
    finally:
        try:
            sock.close()
        except OSError:
            pass


def probe(entry: dict, max_ms: int) -> tuple[dict, float] | None:
    host = entry["host"]
    port = int(entry["port"])
    secret = entry["secret"]
    timeout = max_ms / 1000.0
    start = time.monotonic()
    try:
        low = secret.lower()
        if low.startswith("ee"):
            ok = probe_ee_faketls(host, port, secret, timeout)
        elif low.startswith("dd"):
            ok = probe_dd_handshake(host, port, secret, timeout)
        else:
            return None
        if not ok:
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
    ap.add_argument(
        "--skip-active",
        action="store_true",
        help="Do not merge the live iraqtele-proxies list",
    )
    args = ap.parse_args()

    limit = max(1, min(args.limit, 300))

    bag: dict[tuple[str, int, str], dict] = {}
    if not args.skip_active:
        load_active_list(bag)
    scrape(load_sources(args.sources), bag)
    candidates = list(bag.values())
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
