#!/usr/bin/env python3
"""Self-test for the deck skill (synthetic; not an official score)."""
import json, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
PY = sys.executable
def run(cmd):
    r = subprocess.run([PY] + [str(c) for c in cmd], capture_output=True, text=True)
    return r.returncode, r.stdout, r.stderr

def main():
    work = Path(tempfile.mkdtemp(prefix="deck-selftest-"))
    results = []
    def check(name, cond, detail=""):
        results.append((name, bool(cond), detail))
    spec = SKILL / "examples" / "deck_spec.json"
    out = work / "out"
    rc, so, se = run([SKILL / "scripts" / "build_deck.py", "--spec", spec,
                      "--out", out, "--no-libreoffice"])
    check("build_deck", rc == 0 and (out / "deck.pptx").is_file(), se[-300:])
    rc, so, se = run([SKILL / "scripts" / "validate_deck.py", "--spec", spec, "--out", out])
    checks = json.load(open(out / "checks.json")) if (out / "checks.json").is_file() else {}
    check("validate_deck", checks.get("overall") in ("pass", "warn"),
          json.dumps(checks.get("counts")))
    case = work / "case.json"
    case.write_text(json.dumps({"case_id": "selftest", "output_contract": {"slides": 6}}),
                    encoding="utf-8")
    import shutil as _sh
    _sh.copyfile(spec, work / "deck_spec.json")
    rc, so, se = run([SKILL / "scripts" / "finalize_deck.py", "--case", case,
                      "--work", work, "--out", out])
    # finalize expects work/deck_spec.json
    check("finalize_deck", rc == 0 and (out / "result.json").is_file(), se[-300:])
    tb = subprocess.run([PY, str(SKILL / "scripts" / "time_budget.py"),
                         "--duration", "10", "--audience", "defense"],
                        capture_output=True, text=True)
    check("time_budget", "slides" in tb.stdout.lower() or "min" in tb.stdout, tb.stderr[-200:])
    patch = work / "patch.json"
    patch.write_text(json.dumps({"set_title": "Edited"}), encoding="utf-8")
    edited = work / "edited.json"
    rc, so, se = run([SKILL / "scripts" / "edit_deck.py", "--spec", spec,
                      "--patch", patch, "--out", edited])
    check("edit_deck", rc == 0 and json.load(open(edited))["title"] == "Edited", se[-200:])
    ok = all(r[1] for r in results)
    for name, passed, detail in results:
        print(("PASS" if passed else "FAIL"), name, detail if not passed else "")
    print(json.dumps({"ok": ok, "work": str(work)}))
    sys.exit(0 if ok else 1)

if __name__ == "__main__":
    main()
