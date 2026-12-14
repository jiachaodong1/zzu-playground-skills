#!/usr/bin/env python3
"""Self-test the Skill on the synthetic examples (not official cases)."""
from __future__ import annotations
import json, subprocess, sys, tempfile
from pathlib import Path
HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
CASES = ["mechanism_case", "chart_case", "edit_case"]

def run_case(name, outroot):
    inp = SKILL / "examples" / name / "input"
    work, out = outroot / name / "work", outroot / name / "out"
    r = subprocess.run([sys.executable, str(HERE / "run_case.py"), "--input", str(inp),
                        "--work", str(work), "--out", str(out)],
                       capture_output=True, text=True, timeout=300)
    return r, out

def main():
    root = Path(tempfile.mkdtemp(prefix="biopath-selftest-"))
    results = {}
    ok = True
    for name in CASES:
        r, out = run_case(name, root)
        res = {}
        try:
            res = json.load(open(out / "result.json"))
        except Exception:
            pass
        checks = {
            "exit": r.returncode,
            "status": res.get("status"),
            "editable": bool(res.get("editable_source") and (out / res["editable_source"]).exists()),
            "export": bool(res.get("export_artifact") and (out / res["export_artifact"]).exists()),
            "contract": all(k in res for k in ("case_id", "status", "editable_source",
                                               "export_artifact", "content_map",
                                               "compliance_checks", "exceptions")),
        }
        svg = out / "figure.svg"
        if svg.exists():
            t = svg.read_text(encoding="utf-8", errors="replace")
            checks["svg_text"] = t.count("<text")
            checks["svg_images"] = t.count("<image")
        exp = {}
        try:
            exp = json.load(open(out / "export_report.json"))
        except Exception:
            pass
        png = (exp.get("exports") or {}).get("png") or {}
        checks["png_dpi"] = (png.get("dpi") or [0])[0]
        checks["pdf_text"] = ((exp.get("exports") or {}).get("pdf") or {}).get("text_chars", 0)
        if name == "edit_case" and svg.exists():
            st = svg.read_text(encoding="utf-8", errors="replace")
            checks["edit_labels"] = ("SMAD2" in st and "COL3A1" in st and
                                     "SMAD3" not in st and "COL1A1" not in st)
        results[name] = checks
        good = (checks.get("status") == "success" and checks.get("editable")
                and checks.get("export") and checks.get("contract")
                and checks.get("svg_text", 0) >= 3 and checks.get("svg_images", 0) == 0
                and (checks.get("png_dpi") or 0) >= 200 and checks.get("pdf_text", 0) > 0)
        if name == "edit_case":
            good = good and checks.get("edit_labels")
        ok = ok and good
        print(json.dumps({name: checks}, ensure_ascii=False))
    print(json.dumps({"ok": ok, "out": str(root)}, ensure_ascii=False))
    sys.exit(0 if ok else 1)

if __name__ == "__main__":
    main()
