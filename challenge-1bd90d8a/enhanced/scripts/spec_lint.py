#!/usr/bin/env python3
"""Fast structural lint for figure_spec.json (no rendering)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import read_json

GLYPHS = {"activation", "inhibition", "flow", "containment", "association",
          "phosphorylation", "transcription", "translation", "transport",
          "binding", "expression", "catalysis", "custom"}


def lint(spec):
    errors, warnings = [], []
    if spec.get("schema_version") != "1.0":
        errors.append("schema_version must be '1.0'")
    for k in ("figure_id", "kind", "canvas", "layers", "legend"):
        if k not in spec:
            errors.append(f"missing required field: {k}")
    if spec.get("kind") not in ("schematic", "chart", "composite"):
        errors.append("kind must be schematic|chart|composite")
    canvas = spec.get("canvas") or {}
    for k in ("width", "height"):
        if not canvas.get(k):
            errors.append(f"canvas.{k} is required")
    layers = [l.get("id") for l in spec.get("layers", [])]
    if len(layers) != len(set(layers)):
        errors.append("duplicate layer ids")
    nodes = spec.get("nodes", [])
    ids = [n.get("id") for n in nodes]
    if len(ids) != len(set(ids)):
        errors.append("duplicate node ids")
    node_ids = set(ids)
    for n in nodes:
        if not n.get("id") or not n.get("label"):
            errors.append(f"node missing id/label: {n.get('id')}")
        if n.get("layer") and n["layer"] not in layers:
            errors.append(f"node {n.get('id')} uses unknown layer {n['layer']}")
        if not n.get("source") and n.get("status", "reported") == "reported":
            warnings.append(f"node {n.get('id')} has no source")
    for e in spec.get("edges", []):
        if e.get("from") not in node_ids or e.get("to") not in node_ids:
            errors.append(f"edge {e.get('id')} references a missing node")
        if e.get("kind") not in GLYPHS and not str(e.get("kind", "")).startswith("custom:"):
            errors.append(f"edge {e.get('id')} has unknown kind {e.get('kind')}")
        if e.get("layer") and e["layer"] not in layers:
            errors.append(f"edge {e.get('id')} uses unknown layer {e['layer']}")
        if not e.get("source") and e.get("status", "reported") == "reported":
            warnings.append(f"edge {e.get('id')} has no source")
    legend = spec.get("legend") or []
    keys = [x.get("key") for x in legend]
    if len(keys) != len(set(keys)):
        errors.append("duplicate legend keys")
    if any(not x.get("label") for x in legend):
        errors.append("legend entry without label")
    if spec.get("kind") == "chart":
        if not (spec.get("data") or {}).get("series"):
            errors.append("chart spec has no data.series")
    return errors, warnings


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", required=True)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    spec = read_json(args.spec)
    errors, warnings = lint(spec)
    out = {"ok": not errors, "errors": errors, "warnings": warnings,
           "nodes": len(spec.get("nodes", [])),
           "edges": len(spec.get("edges", [])),
           "legend": len(spec.get("legend", []))}
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print(f"nodes={out['nodes']} edges={out['edges']} legend={out['legend']}")
        for e in errors:
            print("ERROR:", e)
        for w in warnings:
            print("WARN:", w)
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
