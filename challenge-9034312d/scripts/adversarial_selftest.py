#!/usr/bin/env python3
"""Focused labfig adversarial tests using synthetic materials only."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
sys.path.insert(0, str(HERE))
import checks  # noqa: E402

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
        self.tmp = Path(tempfile.mkdtemp(prefix="adv903-", dir=TEST_ROOT))

    def build(self, ir, contract):
        case = self.tmp / "case.json"
        write_json(case, {"case_id": "adv903", "output_contract": contract})
        out = self.tmp / "out"
        proc = subprocess.run([PY, str(HERE / "labfig.py"), "build", "--ir", str(ir),
                               "--out", str(out), "--case", str(case)],
                              capture_output=True, text=True, timeout=300)
        self.assertTrue((out / "result.json").is_file(), proc.stderr + proc.stdout[-1000:])
        return proc, out, json.loads((out / "result.json").read_text())

    def test_borderless_pdf_table_is_caption_bounded_and_namespaced(self):
        pdf = self.tmp / "borderless.pdf"
        make_pdf(pdf)
        proc = subprocess.run([PY, str(HERE / "labfig.py"), "index", "--input", str(pdf),
                               "--out", str(self.tmp / "index.json")],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        index = json.loads((self.tmp / "index.json").read_text())
        tables = index["files"][0]["tables"]
        self.assertTrue(tables)
        table = next(t for t in tables if t["detection"] == "text_caption_fallback")
        self.assertTrue(table["id"].startswith("d1-"))
        self.assertTrue(table["caption_id"].startswith("d1-"))
        self.assertTrue(table["source_blocks"])
        self.assertGreaterEqual(table["n_rows"], 3)

    def test_quote_must_match_cited_file_not_global_corpus(self):
        ir = json.loads((SKILL / "examples" / "demo" / "apparatus_ir.json").read_text())
        ir["entities"][0]["source"]["quote"] = "阶段一：文献与体系筛选"
        base = SKILL / "examples" / "demo"
        report = checks.validate_ir(ir, str(base))
        self.assertFalse(report["ok"])
        self.assertTrue(any(e["code"] == "SOURCE_QUOTE_MISMATCH" for e in report["errors"]))
        target = self.tmp / "bad.json"
        write_json(target, ir)
        proc = subprocess.run([PY, str(HERE / "labfig.py"), "check", "--ir", str(target),
                               "--base-dir", str(base)], capture_output=True, text=True)
        self.assertNotEqual(proc.returncode, 0)

    def test_public_list_contract_is_populated(self):
        fields = ["case_id", "status", "editable_source", "export_artifact",
                  "content_map", "compliance_checks", "exceptions"]
        proc, out, result = self.build(SKILL / "examples" / "demo" / "route_ir.json", fields)
        self.assertEqual(proc.returncode, 0, proc.stdout[-1000:])
        for key in fields:
            self.assertIsNotNone(result.get(key), key)
        self.assertTrue((out / result["editable_source"]).is_file())
        self.assertTrue((out / result["export_artifact"]).is_file())
        self.assertEqual(result["output_contract"], fields)

    def test_custom_contract_artifacts_materialize(self):
        contract = {"editable_source": "Apparatus.final.svg",
                    "export_artifact": "Apparatus.final.pdf",
                    "content_map": "Apparatus.map.json",
                    "compliance_checks": "Apparatus.checks.json"}
        proc, out, result = self.build(SKILL / "examples" / "demo" / "apparatus_ir.json", contract)
        self.assertEqual(proc.returncode, 0, proc.stdout[-1000:])
        for name in contract.values():
            self.assertTrue((out / name).is_file(), name)
        self.assertEqual(result["editable_source"], "Apparatus.final.svg")
        self.assertEqual(result["export_artifact"], "Apparatus.final.pdf")
        self.assertFalse(result["contract_unresolved"])

    def test_unresolved_required_format_is_partial_and_nonzero(self):
        proc, out, result = self.build(SKILL / "examples" / "demo" / "route_ir.json",
                                       {"editable_source": "route.svg",
                                        "export_artifact": "route.tiff"})
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(result["status"], "partial")
        self.assertIn("export_artifact", result["contract_unresolved"])
        self.assertFalse((out / "route.tiff").exists())
        self.assertTrue((out / "route.svg").is_file())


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
