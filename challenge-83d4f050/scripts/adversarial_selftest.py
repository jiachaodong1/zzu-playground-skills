#!/usr/bin/env python3
"""Focused adversarial self-tests; synthetic inputs only, never official cases."""
import copy
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
sys.path.insert(0, str(HERE))
import validate_figure  # noqa: E402

PY = sys.executable
TEST_ROOT = None


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def make_pdf(path):
    import pymupdf
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((50, 100), "Table 1. Borderless measurements", fontsize=10, fontname="hebo")
    rows = [["dose", "WT", "KO"], ["0.1", "1.2", "0.8"], ["1", "3.4", "1.1"],
            ["10", "7.8", "2.2"], ["100", "9.1", "3.0"]]
    for i, row in enumerate(rows):
        for j, cell in enumerate(row):
            page.insert_text((50 + 70 * j, 130 + 15 * i), cell, fontsize=8, fontname="helv")
    doc.save(path)
    doc.close()


class ScopedTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="adv83-", dir=TEST_ROOT))

    def finalize(self, contract, verification=None):
        work, out = self.tmp / "work", self.tmp / "out"
        work.mkdir(parents=True, exist_ok=True)
        out.mkdir(parents=True, exist_ok=True)
        write_json(work / "plan.json", {"case_id": "adv83", "entities": [
            {"id": "E1", "label": "RTK", "type": "protein", "source": {"quote": "RTK"}}],
            "relations": [], "compartments": []})
        write_json(out / "figure_spec.resolved.json", {"title": "adv", "legend": [], "canvas": {}})
        (out / "figure.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'><text>RTK</text></svg>")
        (out / "figure.png").write_bytes(b"png")
        (out / "figure.pdf").write_bytes(b"%PDF-1.4\n")
        write_json(out / "verification_report.json", verification or {"checks": [], "critical_failures": [], "counts": {}})
        write_json(out / "export_report.json", {"exports": {"png": {"dpi": [300]}, "pdf": {"text_chars": 3}}})
        case = self.tmp / "case.json"
        write_json(case, {"case_id": "adv83", "output_contract": contract})
        proc = subprocess.run([PY, str(HERE / "finalize_result.py"), "--case", str(case),
                               "--work", str(work), "--out", str(out)], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return out, json.loads((out / "result.json").read_text())

    def test_borderless_table_and_provenance(self):
        pdf = self.tmp / "borderless.pdf"
        make_pdf(pdf)
        target = self.tmp / "sources.json"
        proc = subprocess.run([PY, str(HERE / "extract_sources.py"), "--input", str(pdf),
                               "--out", str(target)], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        src = json.loads(target.read_text())
        tables = [t for d in src["documents"] for t in d["tables"]
                  if t.get("detection") == "text_caption_fallback"]
        self.assertTrue(tables)
        self.assertIn(tables[0]["caption_id"], src["evidence_index"])
        self.assertTrue(all(b in src["evidence_index"] for b in tables[0]["source_blocks"]))

    def test_wrong_block_cannot_borrow_global_quote(self):
        sources = {"documents": [{"blocks": [
            {"id": "d1-p1-b1", "doc": "a.md", "page": 1, "text": "unrelated"},
            {"id": "d1-p1-b2", "doc": "a.md", "page": 1, "text": "RTK activates RAS"}]}],
            "evidence_index": {
                "d1-p1-b1": {"doc": "a.md", "page": 1, "text": "unrelated"},
                "d1-p1-b2": {"doc": "a.md", "page": 1, "text": "RTK activates RAS"}}}
        spec = {"nodes": [{"id": "E1", "label": "RTK", "source": {
            "doc": "a.md", "page": 1, "block": "d1-p1-b1", "quote": "RTK activates RAS",
            "status": "verified", "span": "S1"}}], "edges": []}
        checks = validate_figure.Checks()
        validate_figure.check_provenance(spec, sources, checks)
        quote = next(c for c in checks.items if c["id"] == "SRC-QUOTE")
        self.assertEqual(quote["status"], "fail")

    def test_list_contract_values_are_not_null(self):
        fields = ["case_id", "status", "editable_source", "export_artifact",
                  "content_map", "compliance_checks", "exceptions"]
        out, result = self.finalize(fields)
        for key in fields:
            self.assertIsNotNone(result.get(key), key)
        self.assertTrue((out / result["editable_source"]).is_file())
        self.assertTrue((out / result["export_artifact"]).is_file())

    def test_custom_map_artifacts_and_content_map_name(self):
        contract = {"editable_source": "Pathway.final.svg", "export_artifact": "Pathway.final.pdf",
                    "content_map": "Pathway.map.json"}
        out, result = self.finalize(contract)
        for name in contract.values():
            self.assertTrue((out / name).is_file(), name)
        self.assertEqual(result["editable_source"], "Pathway.final.svg")
        self.assertEqual(result["export_artifact"], "Pathway.final.pdf")

    def test_tif_substring_does_not_fake_artifact(self):
        out, result = self.finalize({"editable_source": "ok.svg",
                                     "export_artifact": "artifact contains tif"})
        self.assertEqual(result["status"], "partial")
        self.assertIn("export_artifact", result["contract_unresolved"])
        self.assertFalse((out / "artifact contains tif").exists())
        self.assertTrue((out / "ok.svg").is_file())

    def test_major_validation_failure_is_partial_and_runner_nonzero(self):
        inp = self.tmp / "input"
        shutil.copytree(SKILL / "examples" / "mechanism_case" / "input", inp)
        work, out = self.tmp / "work", self.tmp / "out"
        cmd = [PY, str(HERE / "run_case.py"), "--input", str(inp),
               "--work", str(work), "--out", str(out)]
        first = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        self.assertEqual(first.returncode, 0, first.stderr + first.stdout[-500:])
        plan_path = work / "plan.json"
        plan = json.loads(plan_path.read_text())
        plan["curation"] = {"state": "curated"}
        # The quote exists elsewhere in the corpus but not in this cited block.
        plan["entities"][0]["source"]["block"] = "d1-p1-b1"
        bad_plan = self.tmp / "bad-plan.json"
        write_json(bad_plan, plan)
        second = subprocess.run(cmd + ["--plan", str(bad_plan)], capture_output=True,
                                text=True, timeout=300)
        self.assertNotEqual(second.returncode, 0, second.stdout[-1000:])
        result = json.loads((out / "result.json").read_text())
        self.assertEqual(result["status"], "partial")
        self.assertTrue(any(c["id"] == "SRC-QUOTE" and c["status"] == "fail"
                            for c in result["compliance_checks"]))


if __name__ == "__main__":
    root = sys.argv[1] if len(sys.argv) > 1 else None
    if root:
        Path(root).mkdir(parents=True, exist_ok=True)
        TEST_ROOT = root
        sys.argv = [sys.argv[0]]
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(ScopedTests)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print(json.dumps({"tests": result.testsRun, "failures": len(result.failures),
                      "errors": len(result.errors), "ok": result.wasSuccessful()}))
    sys.exit(0 if result.wasSuccessful() else 1)
