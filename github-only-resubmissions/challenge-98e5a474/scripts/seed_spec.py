#!/usr/bin/env python3
"""Build a first-pass figure spec from structured case data or extracted evidence.

Priority:
  1. an explicit figure spec embedded in case.json (used verbatim after normalising keys)
  2. structured nodes/edges/relations in case.json
  3. data tables -> chart spec (when the case is data/chart shaped)
  4. candidate relations from extract_relations.py -> draft relationship schematic
  5. entities only -> node list (no invented edges)

The result is a DRAFT. Every generated element carries its evidence or an
`inferred` status; seed_report.json lists exactly what the agent must verify.
Nothing is fabricated: relations without a quote are marked inferred.

Usage:
  seed_spec.py --case /input/case.json --relations /app/work/relations.json
               --data /app/work/data_model.json --out /app/work/figure_spec.json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (ensure_dir, find_key_paths, now_utc_iso, read_json, slug,
                    write_json)

KIND_MAP = {
    "activate": "activation", "activates": "activation", "activation": "activation",
    "promote": "activation", "promotes": "activation", "promotion": "activation",
    "induce": "activation", "induces": "activation", "induction": "activation",
    "upregulate": "activation", "upregulates": "activation", "upregulation": "activation",
    "enhance": "activation", "enhances": "activation",
    "stimulate": "activation", "stimulates": "activation",
    "drive": "activation", "drives": "activation", "driven": "activation",
    "increase": "activation", "increases": "activation", "increased": "activation",
    "elevate": "activation", "elevates": "activation", "elevated": "activation",
    "trigger": "activation", "triggers": "activation", "triggered": "activation",
    "mediate": "activation", "mediates": "activation", "mediated": "activation",
    "lead_to": "flow", "leads_to": "flow", "result_in": "flow", "results_in": "flow",
    "phosphorylate": "phosphorylation", "phosphorylates": "phosphorylation",
    "phosphorylation": "phosphorylation",
    "inhibit": "inhibition", "inhibits": "inhibition", "inhibition": "inhibition",
    "suppress": "inhibition", "suppresses": "inhibition", "suppression": "inhibition",
    "repress": "inhibition", "represses": "inhibition", "repression": "inhibition",
    "downregulate": "inhibition", "downregulates": "inhibition",
    "block": "inhibition", "blocks": "inhibition",
    "bind": "binding", "binds": "binding", "binding": "binding",
    "interact": "association", "interacts": "association", "interaction": "association",
    "associate": "association", "association": "association",
    "express": "expression", "expresses": "expression", "expression": "expression",
    "transcribe": "transcription", "transcription": "transcription",
    "translate": "translation", "translation": "translation",
    "transport": "transport", "translocate": "transport", "secretion": "transport",
    "contain": "containment", "contains": "containment", "part_of": "containment",
    "component_of": "containment", "contains_species": "containment",
    "flow": "flow", "next": "flow", "leads_to": "flow", "causes": "flow",
    "custom": "custom",
}
KIND_STYLE = {
    "activation": ("#2E7D32", "arrow", "activation"),
    "inhibition": ("#C62828", "tbar", "inhibition"),
    "phosphorylation": ("#6A1B9A", "arrow", "phosphorylation"),
    "binding": ("#1565C0", "line", "binding"),
    "association": ("#616161", "line", "association"),
    "expression": ("#00695C", "arrow", "expression"),
    "transcription": ("#00695C", "arrow", "transcription"),
    "translation": ("#00695C", "arrow", "translation"),
    "transport": ("#0277BD", "arrow", "transport"),
    "containment": ("#616161", "line", "containment"),
    "flow": ("#1565C0", "arrow", "flow"),
    "custom": ("#424242", "arrow", "custom"),
}


def norm_kind(raw, label=""):
    key = str(raw or label or "").strip().lower().replace(" ", "_").replace("-", "_")
    if key in KIND_MAP:
        return KIND_MAP[key]
    for k, v in KIND_MAP.items():
        if k in key:
            return v
    return "custom"


def node_id(label, used):
    base = re.sub(r"[^A-Za-z0-9]+", "-", str(label)).strip("-").lower() or "node"
    base = base[:40]
    n = base
    i = 2
    while n in used:
        n = f"{base}-{i}"
        i += 1
    used.add(n)
    return n


def structured_from_case(case):
    """Find explicit node/edge lists anywhere in the case object."""
    nodes, edges = [], []
    for path, v in find_key_paths(case, ["nodes", "entities", "molecules"]):
        if isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
            for item in v:
                lab = item.get("label") or item.get("name") or item.get("id")
                if lab:
                    nodes.append({"label": str(lab), "raw": item})
            if nodes:
                break
    for path, v in find_key_paths(case, ["edges", "relations", "interactions"]):
        if isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
            for item in v:
                a = item.get("from") or item.get("source") or item.get("subject") or item.get("a")
                b = item.get("to") or item.get("target") or item.get("object") or item.get("b")
                if a is None or b is None:
                    continue
                edges.append({"from": str(a), "to": str(b),
                              "kind": norm_kind(item.get("kind") or item.get("type")
                                                or item.get("relation"), item.get("label", "")),
                              "label": item.get("label") or item.get("predicate") or "",
                              "raw": item})
            if edges:
                break
    return nodes, edges


def spec_from_structured(nodes, edges, case):
    used = set()
    label_to_id = {}
    out_nodes = []
    for n in nodes:
        lab = n["label"]
        nid = node_id(lab, used)
        label_to_id[lab] = nid
        label_to_id[lab.lower()] = nid
        raw = n.get("raw") or {}
        item = {"id": nid, "label": lab, "shape": raw.get("shape") or "rounded"}
        src = raw.get("source")
        if isinstance(src, dict) and src.get("quote"):
            item["source"] = src
        elif raw.get("quote"):
            item["source"] = {"doc": raw.get("doc"), "page": raw.get("page"),
                              "block": raw.get("block"), "quote": raw["quote"]}
        else:
            item["status"] = "inferred"
            item["notes"] = "entity listed in case.json; no per-entity quote supplied"
        out_nodes.append(item)
    out_edges = []
    for i, e in enumerate(edges):
        a = label_to_id.get(e["from"]) or label_to_id.get(str(e["from"]).lower())
        b = label_to_id.get(e["to"]) or label_to_id.get(str(e["to"]).lower())
        if not a or not b:
            continue
        raw = e.get("raw") or {}
        item = {"id": f"e{i + 1}", "from": a, "to": b, "kind": e["kind"],
                "label": e.get("label") or ""}
        if raw.get("quote"):
            item["source"] = {"doc": raw.get("doc"), "page": raw.get("page"),
                              "block": raw.get("block"), "quote": raw["quote"]}
        else:
            item["status"] = "inferred"
            item["notes"] = "relation listed in case.json; confirm direction/kind against a source"
        out_edges.append(item)
    return out_nodes, out_edges


def draft_from_relations(relations, max_nodes=14, max_edges=18):
    cands = [c for c in relations.get("candidate_relations", [])
             if c.get("confidence", 0) >= 0.3]
    if not cands:
        return [], [], []
    # If the task names a figure, keep the draft focused on its caption evidence
    # when that evidence is sufficient; otherwise use the whole paper.
    relevant = [c for c in cands if c.get("figure_relevance", 0) >= 2]
    if relations.get("target_figure") and len(relevant) >= 2:
        cands = relevant + [c for c in cands if c.get("figure_relevance", 0) < 2]
    # score entities by relation participation + mention count + caption relevance
    counts = {e["label"]: e.get("count", 0) for e in relations.get("entities", [])}
    part = {}
    for c in cands:
        w = 1.0 + c.get("confidence", 0) + 0.8 * c.get("figure_relevance", 0)
        part[c["subject"]] = part.get(c["subject"], 0) + w
        part[c["object"]] = part.get(c["object"], 0) + w
    ranked = sorted(part, key=lambda x: -(part[x] + 0.05 * counts.get(x, 0)))
    keep = ranked[:max_nodes]
    used = set()
    nodes = []
    for lab in keep:
        nodes.append({"id": node_id(lab, used), "label": lab, "shape": "rounded"})
    by_label = {n["label"].lower(): n["id"] for n in nodes}
    edges = []
    used_kinds = set()
    for c in cands:
        a = by_label.get(str(c["subject"]).lower())
        b = by_label.get(str(c["object"]).lower())
        if not a or not b or a == b:
            continue
        # Bare co-occurrence is not a relation; keep it in relations.json for
        # human review but do not draw an edge from it.
        if c.get("predicate") == "co-occurs":
            continue
        # Contradictory evidence is left out of the draft; the agent resolves
        # it from the quotes rather than inheriting a coin-flip.
        if c.get("conflict"):
            continue
        if len(edges) >= max_edges:
            break
        kind = c.get("kind", "association")
        if kind not in KIND_STYLE:
            kind = "custom"
        used_kinds.add(kind)
        pred = str(c.get("predicate") or "")
        # The glyph already says activation/inhibition; only annotate an edge
        # when the predicate adds information beyond the kind.
        label = "" if (pred in ("co-occurs",) or norm_kind(pred) == kind) else pred
        item = {"id": f"e{len(edges) + 1}", "from": a, "to": b,
                "kind": kind, "label": label,
                "source": {"doc": c.get("doc"), "page": c.get("page"),
                           "block": c.get("block"), "quote": c.get("quote")},
                "status": "reported" if c.get("confidence", 0) >= 0.6 else "inferred",
                "notes": "; ".join(filter(None, [f"candidate confidence {c.get('confidence')}"]
                                         + list(c.get("review") or [])))}
        edges.append(item)
    # One edge per ordered pair, preferring the most specific relation kind.
    precedence = {"phosphorylation": 7, "binding": 6, "expression": 5,
                  "transcription": 5, "translation": 5, "transport": 4,
                  "containment": 3, "flow": 3, "activation": 2,
                  "inhibition": 2, "association": 1, "custom": 0}
    best_edge = {}
    for e in edges:
        key = (e["from"], e["to"])
        if key not in best_edge or precedence.get(e["kind"], 0) > \
                precedence.get(best_edge[key]["kind"], 0):
            best_edge[key] = e
    edges = list(best_edge.values())
    for i, e in enumerate(edges, start=1):
        e["id"] = f"e{i}"
    # attach a node-level quote where possible
    by_id = {n["id"]: n for n in nodes}
    for e in edges:
        src = e.get("source") or {}
        for nid in (e["from"], e["to"]):
            n = by_id[nid]
            if "source" not in n and src.get("quote"):
                n["source"] = dict(src)
    for n in nodes:
        if "source" not in n:
            n["status"] = "inferred"
            n["notes"] = ("entity appears in a candidate relation whose edge was "
                          "capped or conflicting; attach a source quote or drop it")
    return nodes, edges, sorted(used_kinds)


def entities_only(relations, max_nodes=16):
    ents = relations.get("entities", [])[:max_nodes]
    used = set()
    nodes = []
    for e in ents:
        n = {"id": node_id(e["label"], used), "label": e["label"],
             "shape": "rounded", "status": "inferred",
             "notes": "entity mentioned in sources; relation to other entities not stated"}
        ex = (e.get("examples") or [{}])[0]
        if ex.get("quote"):
            n["source"] = {"doc": ex.get("doc"), "page": ex.get("page"),
                           "block": ex.get("block"), "quote": ex.get("quote")}
        nodes.append(n)
    return nodes


def legend_for_kinds(kinds):
    legend = []
    for k in kinds:
        color, shape, label = KIND_STYLE.get(k, KIND_STYLE["custom"])
        legend.append({"key": k, "label": label, "color": color, "shape": shape})
    return legend


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", required=True)
    ap.add_argument("--relations")
    ap.add_argument("--data")
    ap.add_argument("--out", required=True)
    ap.add_argument("--title", default="")
    args = ap.parse_args()

    case = read_json(args.case)
    relations = read_json(args.relations) if args.relations and os.path.isfile(args.relations) else {}
    data = read_json(args.data) if args.data and os.path.isfile(args.data) else {}
    report = {"mode": None, "needs_review": [], "warnings": []}

    # 1) explicit spec embedded in the case
    explicit = None
    for _, v in find_key_paths(case, ["figure_spec", "figure", "spec", "diagram"]):
        if isinstance(v, dict) and ("nodes" in v or (v.get("kind") == "chart" and "data" in v)):
            explicit = v
            break
    if explicit is not None:
        spec = dict(explicit)
        spec.setdefault("schema_version", "1.0")
        spec.setdefault("figure_id", str(case.get("figure_id") or case.get("case_id") or "figure"))
        spec.setdefault("canvas", {"width": 1400, "height": 900, "background": "#FFFFFF",
                                   "units_per_inch": 100})
        spec.setdefault("style", {"font_family": "DejaVu Sans", "base_font_size": 20})
        spec.setdefault("layers", [{"id": "layer-main", "z": 1},
                                   {"id": "layer-legend", "z": 9}])
        report["mode"] = "case_spec"
        report["needs_review"].append("case-supplied spec used; verify every element source")
        ensure_dir(Path(args.out).parent)
        write_json(args.out, spec)
        write_json(Path(args.out).with_name("seed_report.json"), report)
        print(json.dumps({"out": args.out, "mode": report["mode"]}, indent=2))
        return

    mode_hint = " ".join(str(case.get(k) or "") for k in
                         ("mode", "task_type", "task", "_task", "title"))
    wants_chart = bool(re.search(r"\bchart|plot|bar|scatter|graph\b", mode_hint, re.I))
    nodes, edges = structured_from_case(case)
    kinds = []
    if nodes and edges:
        nodes, edges = spec_from_structured(nodes, edges, case)
        kinds = sorted({e["kind"] for e in edges})
        report["mode"] = "case_structured"
        report["needs_review"].append("case-supplied entity/relation list used; verify direction/kind")
    elif nodes:
        used = set()
        nodes = [{"id": node_id(n["label"], used), "label": n["label"]}
                 for n in nodes]
        report["mode"] = "case_entities"
        report["needs_review"].append("entities only; no relations were supplied - do not invent edges")
    elif wants_chart or not relations.get("candidate_relations"):
        if data.get("specs"):
            spec0 = read_json(data["specs"][0]["spec"])
            report["mode"] = "chart"
            report["needs_review"].append("chart spec generated from a source table; check units/categories")
            ensure_dir(Path(args.out).parent)
            if args.title:
                spec0["title"] = args.title
            write_json(args.out, spec0)
            write_json(Path(args.out).with_name("seed_report.json"), report)
            print(json.dumps({"out": args.out, "mode": report["mode"],
                              "source": data["specs"][0]}, indent=2))
            return
        if nodes:
            report["mode"] = "case_entities"
        else:
            report["mode"] = "empty"
    if not nodes and relations.get("candidate_relations"):
        nodes, edges, kinds = draft_from_relations(relations)
        report["mode"] = "relation_candidates"
        report["needs_review"].extend([
            "every candidate relation must be checked against its quote",
            "confirm inhibition vs activation glyph and upstream->downstream direction",
            "drop candidates that the source does not support",
        ])
        report["warnings"].append("draft contains machine-proposed relations; verify before submission")
    elif not nodes and not wants_chart and relations.get("entities"):
        nodes = entities_only(relations)
        report["mode"] = "entities_only"
        report["needs_review"].append("entities only; author relations from the source text")

    title = args.title or str(case.get("title") or "") or "Relationship schematic"
    if report["mode"] in ("empty", None):
        report["mode"] = "empty"
        report["warnings"].append("no structured data, tables or entities found; "
                                  "inspect the case materials and author the spec by hand")
        title = title if title != "Relationship schematic" else "Figure (draft - no source-derived elements yet)"

    spec = {
        "schema_version": "1.0",
        "figure_id": str(case.get("figure_id") or case.get("case_id") or "figure"),
        "kind": "schematic",
        "title": title,
        "canvas": {"width": max(1200, 180 * max(2, len(nodes)) // 6 + 800),
                   "height": 800, "background": "#FFFFFF", "units_per_inch": 100},
        "style": {"font_family": "DejaVu Sans", "base_font_size": 20,
                  "title_font_size": 30, "legend_font_size": 16},
        "layout": {"direction": "LR", "rank_gap": 130, "node_gap": 46, "margin": 60},
        "layers": [{"id": "layer-main", "z": 1}, {"id": "layer-legend", "z": 9}],
        "groups": [],
        "nodes": nodes,
        "edges": edges,
        "legend": legend_for_kinds(kinds) + ([{"key": "entity", "label": "entity",
                                              "color": "#F5F5F5", "shape": "box"}]
                                             if nodes else []),
        "exports": {"formats": ["svg", "png", "pdf"], "png_dpi": 300},
        "provenance": {"created_by": "seed_spec.py", "reviewed": False,
                       "notes": report["needs_review"]},
    }
    ensure_dir(Path(args.out).parent)
    write_json(args.out, spec)
    write_json(Path(args.out).with_name("seed_report.json"), report)
    print(json.dumps({"out": args.out, "mode": report["mode"],
                      "nodes": len(nodes), "edges": len(edges),
                      "needs_review": report["needs_review"]},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
