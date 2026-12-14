#!/usr/bin/env python3
"""Snapshot the current deck as an immutable version with a change log.

Usage:
  version_deck.py --out /app/output --reason "initial build" [--label draft]
  version_deck.py --out /app/output --list
  version_deck.py --out /app/output --rollback v003 --reason "return to v3"

Each version directory holds copies of the editable deck, spec, evidence map,
checks, render report and a manifest with SHA-256 hashes. A per-slide diff
against the previous version is written when a previous deck exists.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ensure_dir, read_json, write_json, now_utc_iso, sha256_file

KEEP = ["deck.pptx", "deck_spec.json", "evidence_map.json", "checks.json",
        "render_report.json", "render_qa.json", "template_audit.json",
        "deck_diff.json", "provenance.json"]


def history_path(out):
    return Path(out) / "versions" / "history.json"


def load_history(out):
    p = history_path(out)
    if p.is_file():
        try:
            return read_json(p)
        except Exception:
            pass
    return {"versions": [], "current": None}


def next_version(hist):
    nums = []
    for v in hist.get("versions", []):
        m = __import__("re").match(r"v(\d+)$", str(v.get("version") or ""))
        if m:
            nums.append(int(m.group(1)))
    return "v%03d" % ((max(nums) if nums else 0) + 1)


def snapshot(out, reason="", label=""):
    out = Path(out)
    idx = ensure_dir(out / "versions")
    hist = load_history(out)
    ver = next_version(hist)
    vdir = ensure_dir(idx / ver)
    manifest = {"version": ver, "created_at": now_utc_iso(), "reason": reason,
                "label": label, "files": []}
    for name in KEEP:
        src = out / name
        if src.is_file():
            dst = vdir / name
            shutil.copyfile(src, dst)
            manifest["files"].append({"name": name, "bytes": dst.stat().st_size,
                                      "sha256": sha256_file(dst)})
    # per-slide diff against previous version's deck
    prev = None
    for v in reversed(hist.get("versions", [])):
        cand = idx / str(v.get("version")) / "deck.pptx"
        if cand.is_file():
            prev = cand
            break
    if prev and (out / "deck.pptx").is_file():
        try:
            import subprocess
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            from audit_deck import pptx_audit, compare
            diff = compare(pptx_audit(prev), pptx_audit(out / "deck.pptx"))
            write_json(vdir / "diff_from_prev.json", diff)
            manifest["diff_from_prev"] = {k: diff.get(k) for k in
                                          ("old_slides", "new_slides", "added", "removed",
                                           "modified", "unchanged")}
        except Exception as e:
            manifest["diff_error"] = f"{type(e).__name__}: {e}"
    write_json(vdir / "manifest.json", manifest)
    entry = {k: manifest[k] for k in ("version", "created_at", "reason", "label",
                                      "files", "diff_from_prev") if k in manifest}
    hist.setdefault("versions", []).append(entry)
    hist["current"] = ver
    hist["updated_at"] = now_utc_iso()
    write_json(history_path(out), hist)
    return manifest


def rollback(out, ver, reason=""):
    out = Path(out)
    hist = load_history(out)
    vdir = Path(out) / "versions" / ver
    if not (vdir / "deck.pptx").is_file():
        raise SystemExit(f"version {ver} not found under {vdir}")
    restored = []
    for name in KEEP:
        src = vdir / name
        if src.is_file() and name != "deck_spec.json":
            shutil.copyfile(src, out / name)
            restored.append(name)
    # spec too
    if (vdir / "deck_spec.json").is_file():
        shutil.copyfile(vdir / "deck_spec.json", out / "deck_spec.json")
        restored.append("deck_spec.json")
    entry = {"version": "rollback-" + now_utc_iso(), "created_at": now_utc_iso(),
             "reason": f"rollback to {ver}: {reason}", "label": "rollback",
             "restored": restored}
    hist.setdefault("versions", []).append(entry)
    hist["current"] = ver
    write_json(history_path(out), hist)
    return entry


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--reason", default="")
    ap.add_argument("--label", default="")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--rollback")
    args = ap.parse_args()
    if args.list:
        print(json.dumps(load_history(args.out), ensure_ascii=False, indent=2))
        return
    if args.rollback:
        print(json.dumps(rollback(args.out, args.rollback, args.reason),
                         ensure_ascii=False, indent=2))
        return
    if not (Path(args.out) / "deck.pptx").is_file():
        print("ERROR: no deck.pptx to snapshot", file=sys.stderr)
        sys.exit(2)
    print(json.dumps(snapshot(args.out, args.reason, args.label),
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
