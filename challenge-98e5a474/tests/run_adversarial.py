#!/usr/bin/env python3
"""Focused adversarial tests for scoped extraction/contract/provenance fixes."""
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
SCRIPTS = SKILL / "scripts"
sys.path.insert(0, str(SCRIPTS))
import validate_figure  # noqa: E402

PY = sys.executable
TEST_ROOT = None


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


class ScopedTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="adv98-", dir=TEST_ROOT))

    def finalize(self, contract, checks=None):
        work, out = self.tmp / "work", self.tmp / "out"
        work.mkdir(parents=True, exist_ok=True)
        out.mkdir(parents=True, exist_ok=True)
        spec = {"schema_version": "1.0", "figure_id": "adv", "kind": "schematic",
                "nodes": [{"id": "n1", "label": "RTK", "source": {"doc": "s.md", "quote": "RTK"}}],
                "edges": [], "legend": [], "canvas": {}}
        write_json(work / "figure_spec.json", spec)
        (out / "figure.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'><text>RTK</text></svg>")
        (out / "figure.png").write_bytes(b"png")
        (out / "figure.pdf").write_bytes(b"%PDF-1.4\n")
        write_json(out / "checks.json", checks or {"overall": "pass", "counts": {"pass": 1}, "checks": []})
        case = self.tmp / "case.json"
        write_json(case, {"case_id": "adv-case", "output_contract": contract})
        proc = subprocess.run([PY, str(SCRIPTS / "finalize_result.py"), "--case", str(case),
                               "--work", str(work), "--out", str(out)], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return out, json.loads((out / "result.json").read_text())

    def test_borderless_table_has_namespaced_resolving_provenance(self):
        pdf = self.tmp / "table.pdf"
        subprocess.run([PY, str(HERE / "make_test_pdf.py"), str(pdf)], check=True,
                       capture_output=True, text=True)
        out = self.tmp / "sources.json"
        subprocess.run([PY, str(SCRIPTS / "extract_sources.py"), "--input", str(pdf),
                        "--out", str(out)], check=True, capture_output=True, text=True)
        src = json.loads(out.read_text())
        tables = [t for d in src["documents"] for t in d["tables"]
                  if t.get("detection") == "text_caption_fallback"]
        self.assertTrue(tables)
        table = tables[0]
        self.assertTrue(table["id"].startswith("d"))
        self.assertIn(table["caption_id"], src["evidence_index"])
        self.assertTrue(table["source_blocks"])
        self.assertTrue(all(b in src["evidence_index"] for b in table["source_blocks"]))

    def test_quote_from_other_block_is_major_failure(self):
        sources = {"evidence_index": {
            "d1-p1-b1": {"doc": "a.md", "page": 1, "text": "wrong block"},
            "d1-p1-b2": {"doc": "a.md", "page": 1, "text": "RTK activates RAS."},
            "d1-p2-b1": {"doc": "a.md", "page": 2, "text": "RTK activates RAS."},
        }}
        spec = {"nodes": [{"id": "n1", "source": {"doc": "a.md", "page": 1,
                "block": "d1-p1-b1", "quote": "RTK activates RAS."}}], "edges": []}
        checks = []
        validate_figure.check_evidence(spec, sources, checks)
        self.assertTrue(any(c["id"] == "evidence:n1" and c["status"] == "fail" for c in checks))
        spec["nodes"][0]["source"]["block"] = "d1-p1-b2"
        checks = []
        validate_figure.check_evidence(spec, sources, checks)
        self.assertFalse(any(c["id"] == "evidence:n1" and c["status"] == "fail" for c in checks))

    def test_public_list_contract_is_fully_populated(self):
        fields = ["case_id", "status", "editable_source", "export_artifact",
                  "content_map", "compliance_checks", "exceptions"]
        out, result = self.finalize(fields)
        self.assertEqual(result["output_contract"], fields)
        for key in fields:
            self.assertIn(key, result)
            self.assertIsNotNone(result[key])
        self.assertTrue((out / result["editable_source"]).is_file())
        self.assertTrue((out / result["export_artifact"]).is_file())
        self.assertEqual(result["content_map"]["entities"][0]["id"], "n1")

    def test_contract_named_artifacts_are_materialized_exactly(self):
        contract = {"editable_source": "Mechanism.final.svg",
                    "export_artifact": "Mechanism.final.pdf",
                    "content_map": "Mechanism.map.json",
                    "compliance_checks": "Mechanism.checks.json"}
        out, result = self.finalize(contract)
        for filename in contract.values():
            self.assertTrue((out / filename).is_file(), filename)
        self.assertEqual(result["editable_source"], "Mechanism.final.svg")
        self.assertEqual(result["export_artifact"], "Mechanism.final.pdf")
        self.assertFalse(result["contract_unresolved"])

    def test_unsupported_required_export_is_honest_partial(self):
        out, result = self.finalize({"editable_source": "ok.svg",
                                     "export_artifact": "requested.tiff"})
        self.assertTrue((out / "ok.svg").is_file())
        self.assertFalse((out / "requested.tiff").exists())
        self.assertEqual(result["status"], "partial")
        self.assertIn("export_artifact", result["contract_unresolved"])
        self.assertTrue(any(e["code"] == "CONTRACT-UNRESOLVED" for e in result["exceptions"]))

    def test_validation_warning_cannot_finalize_success(self):
        checks = {"overall": "warn", "counts": {"warn": 1},
                  "checks": [{"id": "pdf:text", "status": "warn", "detail": "unverified"}]}
        _, result = self.finalize(["case_id", "status", "editable_source"], checks)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["exceptions"][0]["code"], "pdf:text")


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
