#!/usr/bin/env python3
"""Silent FCM HTTP v1 notify for iraqtele proxy list refresh.

Data-only message to topic ``iraqtele_proxies``:
  type=iraqtele_proxies_refresh, ts=<unix seconds>

Requires env FCM_SERVICE_ACCOUNT_JSON (full service-account JSON).
Missing/invalid secret → exit 0 after logging skip (never fails the job).
Optional env FCM_TS (unix seconds); defaults to now.
"""
from __future__ import annotations

import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request


SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
TOKEN_URI = "https://oauth2.googleapis.com/token"
TOPIC = "iraqtele_proxies"
DATA_TYPE = "iraqtele_proxies_refresh"


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _rsa_sign_pkcs1v15_sha256(pem_pkcs8: str, message: bytes) -> bytes:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    key = serialization.load_pem_private_key(pem_pkcs8.encode("utf-8"), password=None)
    return key.sign(message, padding.PKCS1v15(), hashes.SHA256())


def access_token_from_service_account(sa: dict) -> str:
    now = int(time.time())
    header = _b64url(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode())
    claim = {
        "iss": sa["client_email"],
        "scope": SCOPE,
        "aud": sa.get("token_uri") or TOKEN_URI,
        "iat": now,
        "exp": now + 3600,
    }
    payload = _b64url(json.dumps(claim, separators=(",", ":")).encode())
    signing_input = f"{header}.{payload}".encode("ascii")
    sig = _b64url(_rsa_sign_pkcs1v15_sha256(sa["private_key"], signing_input))
    assertion = f"{header}.{payload}.{sig}"
    body = urllib.parse.urlencode(
        {
            "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
            "assertion": assertion,
        }
    ).encode()
    token_uri = sa.get("token_uri") or TOKEN_URI
    req = urllib.request.Request(
        token_uri,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode())
    token = data.get("access_token")
    if not token:
        raise RuntimeError("oauth token response missing access_token")
    return str(token)


def send_topic_refresh(sa: dict, ts: int) -> None:
    project_id = sa.get("project_id")
    if not project_id:
        raise RuntimeError("service account missing project_id")
    token = access_token_from_service_account(sa)
    url = f"https://fcm.googleapis.com/v1/projects/{project_id}/messages:send"
    message = {
        "message": {
            "topic": TOPIC,
            "data": {
                "type": DATA_TYPE,
                "ts": str(int(ts)),
            },
        }
    }
    raw = json.dumps(message, separators=(",", ":")).encode()
    req = urllib.request.Request(
        url,
        data=raw,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=UTF-8",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        resp.read()


def main() -> int:
    raw = os.environ.get("FCM_SERVICE_ACCOUNT_JSON", "").strip()
    if not raw:
        print("fcm: FCM_SERVICE_ACCOUNT_JSON unset — skip notify", file=sys.stderr)
        return 0
    try:
        sa = json.loads(raw)
    except json.JSONDecodeError as e:
        print(f"fcm: invalid service account JSON — skip ({e})", file=sys.stderr)
        return 0
    if not isinstance(sa, dict) or "private_key" not in sa or "client_email" not in sa:
        print("fcm: service account missing required fields — skip", file=sys.stderr)
        return 0
    ts = int(os.environ.get("FCM_TS") or time.time())
    try:
        send_topic_refresh(sa, ts)
    except (urllib.error.URLError, TimeoutError, OSError, RuntimeError, ValueError, TypeError) as e:
        print(f"fcm: send failed — skip fail ({e})", file=sys.stderr)
        return 0
    print(f"fcm: sent data-only to topic={TOPIC} type={DATA_TYPE} ts={ts}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
