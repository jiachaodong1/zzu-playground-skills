#!/usr/bin/env python3
"""Assemble result.json for a deck case, merging the case output contract.

Usage:
  finalize_deck.py --case /input/case.json --work /app/work --out /app/output
                   [--status auto|success|partial|unable|failed] [--reason ...]
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (ensure_dir, find_key_paths, read_json, write_json,
                    now_utc_iso, sha256_file)


def find_contract(case):
    for _, v in find_key_paths(case, ["output_contract", "outputContract",
                                      "expected_outputs", "required_outputs",
                                      "contract", "outputs"]):
        if isinstance(v, dict):
            return v
    return None


def case_id_of(case, path):
    for k in ("case_id", "caseId", "id"):
        if isinstance(case, dict) and case.get(k):
            return case[k]
    for _, v in find_key_paths(case, ["case_id", "caseId"]):
        if isinstance(v, (str, int)):
            return v
    return Path(path).stem


MAJOR_WARNING_PREFIXES = ("evidence:", "numbers:", "figures:")
MAJOR_WARNING_IDS = {
    "pdf:exists", "pdf:pages", "pdf:text", "previews:count",
    "contract:format", "contract:evidence_map", "contract:previews",
}


def major_warnings(checks):
    """Warnings that prevent an evidence-backed export from being a success."""
    major = []
    for c in checks.get("checks") or []:
        cid = str(c.get("id") or "")
        if c.get("status") == "warn" and (
                cid.startswith(MAJOR_WARNING_PREFIXES) or cid in MAJOR_WARNING_IDS):
            major.append(c)
    return major


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--status", default="auto")
    ap.add_argument("--reason", default="")
    args = ap.parse_args()
    case = read_json(args.case)
    out = ensure_dir(args.out)
    spec_path = Path(args.work) / "deck_spec.json"
    spec = read_json(spec_path) if spec_path.is_file() else {}
    checks = read_json(out / "checks.json") if (out / "checks.json").is_file() else {}
    render = read_json(out / "render_report.json") if (out / "render_report.json").is_file() else {}
    if spec_path.is_file():
        shutil.copyfile(spec_path, out / "deck_spec.json")
    status = args.status
    major = major_warnings(checks)
    if status == "auto":
        if (checks.get("counts") or {}).get("fail"):
            status = "partial"
        elif (out / "deck.pptx").is_file():
            status = "success"
        else:
            status = "failed"
    # Do not let an explicit --status success conceal unresolved evidence or
    # export warnings.  Non-success terminal states (unable/failed) are kept.
    if status == "success" and major:
        status = "partial"
    if status == "partial" and not args.reason:
        if major:
            ids = [str(c.get("id")) for c in major]
            args.reason = ("major evidence/export warnings require review: "
                           + ", ".join(ids[:8]) + "; see checks.json")
        else:
            args.reason = "validation reported failing checks; see checks.json"
    artifacts = []
    if (out / "deck.pptx").is_file():
        artifacts.append({"role": "editable_presentation", "path": "deck.pptx",
                          "format": "pptx", "bytes": (out / "deck.pptx").stat().st_size,
                          "sha256": sha256_file(out / "deck.pptx"), "editable": True})
    if (out / "deck.pdf").is_file():
        artifacts.append({"role": "render_pdf", "path": "deck.pdf", "format": "pdf",
                          "bytes": (out / "deck.pdf").stat().st_size,
                          "renderer": render.get("renderer"),
                          "vector": "pillow" not in str(render.get("renderer") or "")})
    prevs = sorted((out / "previews").glob("slide-*.png")) if (out / "previews").is_dir() else []
    for p in prevs:
        artifacts.append({"role": "preview", "path": f"previews/{p.name}",
                          "format": "png", "bytes": p.stat().st_size})
    fig_index = Path(args.work) / "figures" / "figures_index.json"
    if fig_index.is_file():
        shutil.copyfile(fig_index, out / "figures_index.json")
        artifacts.append({"role": "figures_index", "path": "figures_index.json",
                          "bytes": (out / "figures_index.json").stat().st_size})
    for name, role in (("deck_spec.json", "deck_spec"), ("evidence_map.json", "evidence_map"),
                       ("checks.json", "checks"), ("render_report.json", "render_report")):
        if (out / name).is_file():
            artifacts.append({"role": role, "path": name,
                              "bytes": (out / name).stat().st_size})
    evidence = []
    uncertainty = []
    for s in spec.get("slides", []):
        src = s.get("source") or {}
        if src:
            evidence.append({"slide_id": s.get("id"), "claim": s.get("claim"),
                             "doc": src.get("doc"), "page": src.get("page"),
                             "block": src.get("block"), "quote": src.get("quote")})
        for f in (s.get("figures") or []):
            fsrc = f.get("source") or {}
            evidence.append({"slide_id": s.get("id"), "kind": "figure",
                             "path": f.get("path"),
                             "label": f.get("label") or fsrc.get("label"),
                             "caption": f.get("caption") or fsrc.get("caption"),
                             "doc": fsrc.get("doc"), "page": fsrc.get("page")})
        if not s.get("source") and s.get("layout") in ("bullets", "bullets_figure", "figure", "two_column"):
            uncertainty.append({"slide_id": s.get("id"), "status": "unknown",
                                "reason": "content slide has no source pointer"})
    for c in (checks.get("checks") or []):
        if c.get("status") == "warn":
            uncertainty.append({"slide_id": None, "status": "warning",
                                "reason": f"{c['id']}: {c['detail']}"})
    provenance = {
        "created_at": now_utc_iso(), "deck_id": spec.get("deck_id"),
        "case_id": case_id_of(case, args.case),
        "generator": "editable-academic-deck skill",
        "renderer": render.get("renderer"),
        "template": render.get("template"),
        "checks_overall": checks.get("overall"),
        "uncertainty": uncertainty,
    }
    write_json(out / "provenance.json", provenance)
    artifacts.append({"role": "provenance", "path": "provenance.json"})
    result = {
        "case_id": case_id_of(case, args.case),
        "status": status,
        "summary": (f"Built {len(spec.get('slides', []))}-slide editable deck "
                    f"({spec.get('audience') or 'audience unspecified'}) with speaker notes, "
                    f"evidence map and previews; validation {checks.get('overall', 'not run')}."),
        "reason": args.reason or None,
        "artifacts": artifacts,
        "evidence": evidence,
        "uncertainty": uncertainty,
        "changes": [
            {"action": "extracted paper/material sources with page/block locations"},
            {"action": "designed slide claims, evidence map and timing"},
            {"action": "generated editable PPTX with notes and theme"},
            {"action": "rendered PDF/PNG previews and validated slide/export contracts"},
        ],
        "checks": {"overall": checks.get("overall"), "counts": checks.get("counts")},
        "output_contract": find_contract(case),
    }
    for k, v in (find_contract(case) or {}).items():
        if k not in result:
            result[k] = v
    write_json(out / "result.json", result)
    print(json.dumps({"ok": True, "status": status, "artifacts": len(artifacts),
                      "result": str(out / "result.json")}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
