#!/usr/bin/env python3
"""Orphan-branch helpers: FCM throttle prepare + record last_fcm_ts.

prepare:
  Reads new/prev proxies + prev meta; writes meta.json and prints should_fcm=0|1.

record-fcm:
  Sets last_fcm_ts=now on meta.json (after a successful notify).

notify (optional convenience):
  Runs fcm_notify.py once; exits 0 always; prints fcm_sent=0|1.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

NEW_PATH = Path("/tmp/iraqtele-proxy/proxies.json")
PREV_PROXIES = Path("/tmp/iraqtele-proxy-prev/proxies.json")
PREV_META = Path("/tmp/iraqtele-proxy-prev/meta.json")
OUT_META = Path("/tmp/iraqtele-proxy-publish/meta.json")
NOTIFY = Path(__file__).resolve().parent / "fcm_notify.py"


def proxy_key(p: dict) -> tuple:
    return (str(p.get("host", "")).lower(), int(p.get("port", 0)), str(p.get("secret", "")))


def load_meta(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else {}
    except Exception as e:
        print(f"meta unreadable ({path}): {e}", file=sys.stderr)
        return {}


def cmd_prepare(_: argparse.Namespace) -> int:
    new_list = json.loads(NEW_PATH.read_text(encoding="utf-8"))
    if not isinstance(new_list, list):
        print("error: proxies.json must be a list", file=sys.stderr)
        return 1
    new_set = {proxy_key(p) for p in new_list if isinstance(p, dict)}

    old_set: set = set()
    if PREV_PROXIES.is_file():
        try:
            old_list = json.loads(PREV_PROXIES.read_text(encoding="utf-8"))
            if isinstance(old_list, list):
                old_set = {proxy_key(p) for p in old_list if isinstance(p, dict)}
        except Exception as e:
            print(f"prev proxies unreadable: {e}", file=sys.stderr)

    meta = load_meta(PREV_META)
    now = int(time.time())
    last_fcm = int(meta.get("last_fcm_ts") or 0)
    age_h = (now - last_fcm) / 3600.0 if last_fcm else 1e9
    # Jaccard distance: fraction of the union that differs (0..1).
    union = old_set | new_set
    changed_ratio = (len(old_set.symmetric_difference(new_set)) / len(union)) if union else 1.0
    should_fcm = (age_h >= 3.0) or (changed_ratio > 0.30)
    print(
        f"throttle: age_h={age_h:.2f} changed_ratio={changed_ratio:.3f} should_fcm={should_fcm}",
        file=sys.stderr,
    )

    meta_out = {
        "updated_at": now,
        "count": len(new_list),
        "last_fcm_ts": last_fcm,
        "last_changed_ratio": round(changed_ratio, 4),
    }
    OUT_META.parent.mkdir(parents=True, exist_ok=True)
    OUT_META.write_text(json.dumps(meta_out, separators=(",", ":")) + "\n", encoding="utf-8")

    # Machine-readable for the shell step.
    print(f"should_fcm={1 if should_fcm else 0}")
    print(f"fcm_ts={now}")

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(
                f"- fcm_throttle: should={should_fcm} age_h={age_h:.2f} "
                f"changed={changed_ratio:.1%}\n"
            )
    return 0


def cmd_notify(args: argparse.Namespace) -> int:
    env = os.environ.copy()
    if args.ts:
        env["FCM_TS"] = str(args.ts)
    proc = subprocess.run(
        [sys.executable, str(NOTIFY)],
        env=env,
        capture_output=True,
        text=True,
    )
    if proc.stderr:
        sys.stderr.write(proc.stderr)
    if proc.stdout:
        sys.stdout.write(proc.stdout)
    sent = "fcm: sent data-only" in (proc.stderr or "")
    print(f"fcm_sent={1 if sent else 0}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(f"- fcm: **{'sent' if sent else 'skipped'}**\n")
    return 0


def cmd_record_fcm(args: argparse.Namespace) -> int:
    meta = load_meta(OUT_META)
    if not meta:
        meta = load_meta(PREV_META)
    now = int(args.ts or time.time())
    meta["last_fcm_ts"] = now
    meta["last_fcm_attempt_ts"] = now
    OUT_META.parent.mkdir(parents=True, exist_ok=True)
    OUT_META.write_text(json.dumps(meta, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"recorded last_fcm_ts={now}", file=sys.stderr)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("prepare", help="Write meta.json + print should_fcm")
    p_notify = sp.add_parser("notify", help="Send FCM if secret present")
    p_notify.add_argument("--ts", type=int, default=0)
    p_rec = sp.add_parser("record-fcm", help="Bump last_fcm_ts on meta.json")
    p_rec.add_argument("--ts", type=int, default=0)
    args = ap.parse_args()
    if args.cmd == "prepare":
        return cmd_prepare(args)
    if args.cmd == "notify":
        return cmd_notify(args)
    if args.cmd == "record-fcm":
        return cmd_record_fcm(args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
