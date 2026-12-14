#!/usr/bin/env python3
"""Version snapshots, per-slide diffs and rollback for a generated deck.

Every snapshot is immutable under ``OUT/versions/<label>/`` and records SHA-256
hashes plus a per-slide fingerprint (title, body, notes, pictures, layout).  The
next snapshot stores a ``diff_from_prev.json`` that says exactly which slides
changed and in which field, so "what changed and why" is auditable.  Rollback
restores a previous snapshot into ``OUT`` and records the action.

Usage:
  python3 version_deck.py snapshot --out OUT --work WORK [--label vNNN] [--note TEXT]
  python3 version_deck.py rollback --out OUT --version vNNN
  python3 version_deck.py list --out OUT
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import deckkit as dk


SNAPSHOT_FILES = ("deck.pptx", "deck.pdf", "plan.json", "audit.json",
                  "evidence_map.json", "slide_manifest.json", "render_report.json",
                  "build_log.json", "notes.md", "result.json")


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _shape_text(shape):
    try:
        if shape.has_text_frame:
            return shape.text_frame.text
        if getattr(shape, "has_table", False):
            return "\n".join(c.text for row in shape.table.rows for c in row.cells)
    except Exception:
        pass
    return ""


def slide_fingerprints(pptx_path):
    prs = dk.Presentation(pptx_path)
    out = []
    for idx, slide in enumerate(prs.slides, start=1):
        title = ""
        t = dk.title_placeholder(slide)
        if t is not None:
            title = t.text_frame.text.strip()
        body = []
        figures = []
        layout = ""
        try:
            layout = str(slide.slide_layout.part.partname)
        except Exception:
            pass
        for shape in slide.shapes:
            if t is not None and shape is t:
                continue
            txt = _shape_text(shape).strip()
            if txt:
                body.append({"name": shape.name, "text": txt})
            try:
                if hasattr(shape, "image"):
                    blob = shape.image.blob
                    figures.append({"name": shape.name,
                                    "sha256": hashlib.sha256(blob).hexdigest(),
                                    "px": list(shape.image.size),
                                    "in": [round((shape.width or 0) / dk.EMU_IN, 3),
                                           round((shape.height or 0) / dk.EMU_IN, 3)]})
            except Exception:
                pass
        notes = ""
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame.text.strip()
        payload = {"title": title, "body": body, "figures": figures,
                   "notes": notes, "layout": layout}
        digest = hashlib.sha256(
            json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        out.append({"slide": idx, "hash": digest, "title": title,
                    "body_text": "\n".join(b["text"] for b in body),
                    "notes": notes, "figure_hashes": [f["sha256"] for f in figures],
                    "layout": layout, "body": body, "figures": figures})
    return out


def _changed_fields(prev, cur):
    changed = []
    if prev.get("title") != cur.get("title"):
        changed.append("title")
    if prev.get("body") != cur.get("body"):
        changed.append("body")
    if prev.get("notes") != cur.get("notes"):
        changed.append("notes")
    if prev.get("figure_hashes") != cur.get("figure_hashes"):
        changed.append("figures")
    if prev.get("layout") != cur.get("layout"):
        changed.append("layout")
    return changed


def _diff(prev_slides, cur_slides):
    n = max(len(prev_slides), len(cur_slides))
    added, removed, changed, unchanged = [], [], [], []
    for i in range(n):
        p = prev_slides[i] if i < len(prev_slides) else None
        c = cur_slides[i] if i < len(cur_slides) else None
        if p is None:
            added.append({"slide": c["slide"], "title": c["title"]})
        elif c is None:
            removed.append({"slide": p["slide"], "title": p["title"]})
        elif p.get("hash") == c.get("hash"):
            unchanged.append(c["slide"])
        else:
            fields = _changed_fields(p, c)
            changed.append({
                "slide": c["slide"], "fields": fields,
                "title_before": p.get("title"), "title_after": c.get("title"),
                "body_after": c.get("body_text", "")[:220],
                "notes_after": c.get("notes", "")[:220]})
    return {"slides_before": len(prev_slides), "slides_after": len(cur_slides),
            "added": added, "removed": removed, "changed": changed,
            "unchanged_count": len(unchanged),
            "changed_count": len(changed)}


def _next_label(versions_dir, index):
    used = {v.get("label") for v in index.get("versions", [])}
    n = 1
    while f"v{n:03d}" in used:
        n += 1
    return f"v{n:03d}"


def _load_index(versions_dir):
    path = versions_dir / "index.json"
    if path.exists():
        return dk.jload(path, {"versions": []}) or {"versions": []}
    return {"versions": []}


def snapshot(out, work, label=None, note=""):
    out = Path(out)
    work = Path(work)
    versions = out / "versions"
    versions.mkdir(parents=True, exist_ok=True)
    index = _load_index(versions)
    label = re.sub(r"[^A-Za-z0-9_.-]", "_", label or _next_label(versions, index))
    dest = versions / label
    if dest.exists():
        raise SystemExit(f"version {label} already exists: {dest}")
    dest.mkdir(parents=True)
    files = {}
    for name in SNAPSHOT_FILES:
        for base in (out, work):
            src = base / name
            if src.exists() and src.is_file():
                shutil.copy2(src, dest / name)
                files[name] = {"bytes": src.stat().st_size, "sha256": _sha256(src)}
                break
    prev = None
    if index.get("versions"):
        prev_entry = index["versions"][-1]
        prev_path = versions / prev_entry["label"] / "snapshot.json"
        if prev_path.exists():
            prev = dk.jload(prev_path, None)
    cur_slides = slide_fingerprints(dest / "deck.pptx") if (dest / "deck.pptx").exists() else []
    diff = _diff(prev.get("slides", []) if prev else [], cur_slides) if prev else {
        "slides_before": 0, "slides_after": len(cur_slides),
        "note": "initial snapshot"}
    snap = {
        "label": label, "created_utc": dk.now_iso(), "kind": "deck_snapshot",
        "note": note or "", "files": files,
        "slide_count": len(cur_slides),
        "slides": cur_slides,
        "plan_sha256": files.get("plan.json", {}).get("sha256"),
        "audit_status": (dk.jload(dest / "audit.json", {}) or {}).get("status")
        if (dest / "audit.json").exists() else None,
        "render_status": (dk.jload(dest / "render_report.json", {}) or {}).get("status")
        if (dest / "render_report.json").exists() else None,
        "diff_from_prev": diff,
    }
    dk.jdump(dest / "snapshot.json", snap)
    dk.jdump(dest / "diff_from_prev.json", diff)
    index.setdefault("versions", []).append({
        "label": label, "created_utc": snap["created_utc"], "note": snap["note"],
        "slide_count": len(cur_slides), "changed_from_prev": diff.get("changed_count", 0),
        "audit_status": snap["audit_status"]})
    index["current"] = label
    dk.jdump(versions / "index.json", index)
    print(f"snapshot {label}: {len(cur_slides)} slides, "
          f"{diff.get('changed_count', 0)} changed -> {dest}")
    return dest


def rollback(out, version):
    out = Path(out)
    versions = out / "versions"
    src = versions / version
    if not src.exists():
        raise SystemExit(f"version not found: {src}")
    snap = dk.jload(src / "snapshot.json", {}) or {}
    restored = []
    for name in SNAPSHOT_FILES:
        f = src / name
        if f.exists():
            shutil.copy2(f, out / name)
            restored.append(name)
    record = {"action": "rollback", "to_version": version,
              "created_utc": dk.now_iso(), "restored": restored,
              "note": snap.get("note", "")}
    dk.jdump(out / "rollback.json", record)
    index = _load_index(versions)
    index["current"] = version
    index["last_rollback"] = record
    dk.jdump(versions / "index.json", index)
    print(f"rolled back {restored} to {version}")
    return record


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("snapshot")
    s.add_argument("--out", required=True)
    s.add_argument("--work", default="work")
    s.add_argument("--label", default=None)
    s.add_argument("--note", default="")
    r = sub.add_parser("rollback")
    r.add_argument("--out", required=True)
    r.add_argument("--version", required=True)
    l = sub.add_parser("list")
    l.add_argument("--out", required=True)
    args = ap.parse_args()
    if args.cmd == "snapshot":
        snapshot(args.out, args.work, args.label, args.note)
    elif args.cmd == "rollback":
        rollback(args.out, args.version)
    else:
        versions = Path(args.out) / "versions"
        print(json.dumps(_load_index(versions), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
