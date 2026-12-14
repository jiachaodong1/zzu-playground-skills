#!/usr/bin/env python3
"""Topic-specific lint for a figure spec (in addition to validate_figure.py)."""
import argparse, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import read_json, write_json, now_utc_iso


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", required=True)
    ap.add_argument("--topic", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    cfg = read_json(args.topic)
    spec = read_json(args.spec)
    fam = cfg.get("family")
    checks = []
    def add(cid, status, detail):
        checks.append({"id": cid, "status": status, "detail": detail})
    nodes = spec.get("nodes", [])
    edges = spec.get("edges", [])
    ids = {n.get("id") for n in nodes}
    roles = set(cfg.get("roles", []))
    rels = set(cfg.get("relations", []))
    for n in nodes:
        r = n.get("role", "entity")
        if roles and r not in roles:
            add("role:" + str(n.get("id")), "warn", f"role {r!r} not in topic vocabulary")
        if not n.get("source") and n.get("status", "reported") == "reported":
            add("source:" + str(n.get("id")), "fail", "node has no source")
    for e in edges:
        if e.get("kind") not in rels and rels:
            add("relation:" + str(e.get("id")), "fail",
                f"edge kind {e.get('kind')!r} not in topic vocabulary {sorted(rels)}")
        if not e.get("source") and e.get("status", "reported") == "reported":
            add("source:" + str(e.get("id")), "fail", "edge has no source")
    if fam == "chart":
        data = spec.get("data") or {}
        series = data.get("series") or []
        if not series:
            add("chart:series", "fail", "chart has no data series")
        legend = {str(x.get("label", "")).strip().lower() for x in spec.get("legend", [])}
        for s in series:
            name = str(s.get("name", "")).strip().lower()
            if name and name not in legend:
                add("chart:legend:" + str(s.get("name")), "fail",
                    "series name is not in the legend")
            if not s.get("values"):
                add("chart:values:" + str(s.get("name")), "fail", "series has no values")
            if not s.get("source"):
                add("chart:source:" + str(s.get("name")), "warn", "series has no source")
        if not (data.get("x_unit") or data.get("y_unit")):
            add("chart:units", "warn", "data has no x_unit/y_unit")
    elif fam == "bio":
        compartments = [g for g in spec.get("groups", []) if g.get("label")]
        if not compartments:
            add("bio:compartments", "warn", "no compartment groups; place entities in explicit compartments")
        for n in nodes:
            if n.get("role") in ("protein", "gene", "complex") and not n.get("notes"):
                add("bio:localization:" + str(n.get("id")), "warn",
                    "entity has no localization note")
        for e in edges:
            if e.get("kind") == "inhibition" and e.get("notes") is None:
                add("bio:inhibition:" + str(e.get("id")), "warn",
                    "inhibition edge without a note/quote explaining the block")
    elif fam == "apparatus":
        degree = {i: 0 for i in ids}
        for e in edges:
            if e.get("from") in degree: degree[e["from"]] += 1
            if e.get("to") in degree: degree[e["to"]] += 1
        for n in nodes:
            if n.get("role") in ("note", "annotation", "process_step"):
                continue
            if degree.get(n.get("id"), 0) == 0:
                add("apparatus:unconnected:" + str(n.get("id")), "fail",
                    "component has no connection")
        phases = [g for g in spec.get("groups", []) if g.get("label")]
        if len(phases) < 2:
            add("apparatus:phases", "warn", "technical route has fewer than two phase groups")
    elif fam == "ga":
        panel_roles = {n.get("role") for n in nodes}
        for need in ("problem", "method", "result", "conclusion"):
            if need not in panel_roles:
                add("ga:panel:" + need, "warn", f"no node with role {need!r}")
        for n in nodes:
            if n.get("role") == "key_number" and not n.get("source"):
                add("ga:number:" + str(n.get("id")), "fail",
                    "key number has no source quote")
        text_len = sum(len(str(n.get("label", ""))) for n in nodes)
        max_len = int(cfg.get("max_text_chars", 900))
        if text_len > max_len:
            add("ga:text_volume", "warn",
                f"{text_len} label chars > {max_len}; a graphical abstract should stay terse")
    else:
        for n in nodes:
            if n.get("role") not in roles and roles:
                add("role:" + str(n.get("id")), "warn", "role outside vocabulary")
    fails = [c for c in checks if c["status"] == "fail"]
    warns = [c for c in checks if c["status"] == "warn"]
    report = {"created_at": now_utc_iso(), "topic": cfg.get("title_zh"),
              "family": fam, "overall": "fail" if fails else ("warn" if warns else "pass"),
              "counts": {"fail": len(fails), "warn": len(warns)}, "checks": checks}
    write_json(args.out, report)
    print(json.dumps({"overall": report["overall"], "counts": report["counts"],
                      "fails": [c["id"] + ": " + c["detail"] for c in fails][:10],
                      "warns": [c["id"] + ": " + c["detail"] for c in warns][:10]},
                     ensure_ascii=False, indent=2))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
