#!/usr/bin/env python3
"""Validate an academic deck against its spec, timing, evidence and exports.

Usage:
  validate_deck.py --spec deck_spec.json --out OUTDIR [--require pdf,png]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (ensure_dir, norm_text, read_json, write_json, now_utc_iso,
                    contains_quote, sha256_file)

CONTENT_LAYOUTS = {"bullets", "bullets_figure", "figure", "two_column", "quote"}
META_LAYOUTS = {"title", "section", "closing"}


def check(checks, cid, status, detail):
    checks.append({"id": cid, "status": status, "detail": detail})


def pdf_pages(path):
    exe = shutil.which("pdfinfo")
    if exe:
        try:
            r = subprocess.run([exe, path], capture_output=True, text=True, timeout=60)
            m = re.search(r"^Pages:\s+(\d+)", r.stdout, re.M)
            if m:
                return int(m.group(1))
        except Exception:
            pass
    try:
        data = Path(path).read_bytes()
        return len(re.findall(rb"/Type\s*/Page\b", data))
    except Exception:
        return None


def pdf_text(path):
    exe = shutil.which("pdftotext")
    if not exe:
        return None
    try:
        r = subprocess.run([exe, path, "-"], capture_output=True, text=True, timeout=90)
        return r.stdout if r.returncode == 0 else None
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--sources", help="sources.json from extract_sources.py (enables quote/number/figure verification)")
    ap.add_argument("--case", help="case.json; validates the output_contract slide count/notes/format")
    ap.add_argument("--template-audit", help="template audit from audit_deck.py")
    ap.add_argument("--starting-audit", help="starting deck audit from audit_deck.py")
    ap.add_argument("--work", help="work dir holding talk_contract.json, claim_ledger.json, ...")
    ap.add_argument("--backup-spec", help="backup_spec.json produced from talk_plan.json")
    args = ap.parse_args()
    spec = read_json(args.spec)
    out = Path(args.out)
    checks = []
    sources = None
    src_path = Path(args.sources) if args.sources else None
    if src_path is None:
        for cand in (Path(args.spec).resolve().parent / "sources.json",
                     out.parent / "sources.json", Path.cwd() / "sources.json"):
            if cand.is_file():
                src_path = cand
                break
    if src_path and src_path.is_file():
        try:
            sources = read_json(src_path)
        except Exception as e:
            check(checks, "sources:read", "warn", f"cannot read sources: {e}")
    contract = None
    if args.case and os.path.isfile(args.case):
        try:
            case = read_json(args.case)
            from common import find_key_paths
            for _, v in find_key_paths(case, ["output_contract", "outputContract",
                                              "expected_outputs", "required_outputs"]):
                if isinstance(v, dict):
                    contract = v
                    break
        except Exception as e:
            check(checks, "case:read", "warn", f"cannot read case contract: {e}")
    slides = spec.get("slides") or []
    ids = [s.get("id") for s in slides]
    if not slides:
        check(checks, "spec:slides", "fail", "deck has no slides")
    if len(ids) != len(set(ids)):
        check(checks, "spec:unique_ids", "fail", "duplicate slide ids")
    else:
        check(checks, "spec:unique_ids", "pass", f"{len(ids)} unique slide ids")
    valid_layouts = {"title", "section", "bullets", "bullets_figure", "figure",
                     "two_column", "quote", "closing"}
    bad = [s.get("id") for s in slides if s.get("layout") not in valid_layouts]
    check(checks, "spec:layouts", "fail" if bad else "pass",
          f"invalid layouts: {bad}" if bad else "all layouts valid")
    for s in slides:
        if not str(s.get("title", "")).strip():
            check(checks, "spec:title:" + str(s.get("id")), "fail",
                  "slide has no title")
    # timing and slide count
    duration = float(spec.get("duration_min") or 0)
    timings = [float(s.get("timing_s") or 0) for s in slides]
    if duration:
        total_t = sum(timings)
        if total_t:
            ratio = total_t / (duration * 60)
            status = "pass" if 0.9 <= ratio <= 1.1 else "warn"
            check(checks, "timing:sum", status,
                  f"slide timings total {total_t:.0f}s vs {duration*60:.0f}s")
            check(checks, "timing:exact",
                  "pass" if abs(total_t - duration * 60) <= 1 else "warn",
                  f"per-slide seconds sum to {total_t:.0f}s; duration budget {duration*60:.0f}s")
            short = [s.get("id") for s, t in zip(slides, timings) if t < 15]
            check(checks, "timing:per_slide", "fail" if short else "pass",
                  f"slides with fewer than 15 seconds: {short[:8]}" if short else
                  f"every slide has a speakable time (min {min(timings):.0f}s)")
        target = spec.get("target_slides") or round(duration / 1.4)
        if abs(len(slides) - target) > max(2, round(target * 0.25)):
            check(checks, "timing:slide_count", "warn",
                  f"{len(slides)} slides vs target {target} for {duration:.0f} min")
        else:
            check(checks, "timing:slide_count", "pass",
                  f"{len(slides)} slides fits {duration:.0f} min (target {target})")
    else:
        check(checks, "timing:duration", "warn", "spec has no duration_min")
    # evidence and notes
    content = [s for s in slides if s.get("layout") in CONTENT_LAYOUTS]
    no_source = [s.get("id") for s in content if not (s.get("source") or s.get("claim"))]
    if no_source:
        check(checks, "evidence:source", "warn",
              f"content slides without source/claim: {no_source}")
    else:
        check(checks, "evidence:source", "pass",
              "every content slide carries a source or a claim")
    no_notes = [s.get("id") for s in content if not str(s.get("notes", "")).strip()]
    if no_notes:
        check(checks, "notes:present", "warn",
              f"content slides without speaker notes: {no_notes}")
    else:
        check(checks, "notes:present", "pass", "every content slide has speaker notes")
    # text volume / overflow heuristics
    warnings = []
    for s in slides:
        chars = sum(len(str(b)) for b in (s.get("bullets") or []))
        chars += sum(len(str(b)) for b in (s.get("left_bullets") or []))
        chars += sum(len(str(b)) for b in (s.get("right_bullets") or []))
        if chars > 700:
            warnings.append((s.get("id"), chars))
    if warnings:
        check(checks, "text:volume", "warn",
              f"slides with >700 body chars: {warnings[:6]}")
    else:
        check(checks, "text:volume", "pass", "body text volume is presentation-sized")
    # pptx structure
    pptx = out / "deck.pptx"
    if not pptx.is_file():
        check(checks, "pptx:exists", "fail", "missing deck.pptx")
    else:
        try:
            with zipfile.ZipFile(pptx) as z:
                names = z.namelist()
                slide_files = [n for n in names if re.match(r"ppt/slides/slide\d+\.xml$", n)]
                notes_files = [n for n in names if re.match(r"ppt/notesSlides/notesSlide\d+\.xml$", n)]
                types = z.read("[Content_Types].xml").decode("utf-8", "replace")
                pres = z.read("ppt/presentation.xml").decode("utf-8", "replace")
            ok = "[Content_Types].xml" in names and "ppt/presentation.xml" in names
            check(checks, "pptx:structure", "pass" if ok else "fail",
                  f"{len(slide_files)} slides, {len(notes_files)} notes, {len(names)} parts")
            if len(slide_files) != len(slides):
                check(checks, "pptx:slide_count", "fail",
                      f"PPTX has {len(slide_files)} slides, spec has {len(slides)}")
            else:
                check(checks, "pptx:slide_count", "pass",
                      f"PPTX slide count matches spec ({len(slide_files)})")
            if len(notes_files) < len(content):
                check(checks, "pptx:notes", "warn",
                      f"{len(notes_files)} notes slides for {len(content)} content slides")
            else:
                check(checks, "pptx:notes", "pass",
                      f"{len(notes_files)} notes slides present")
            if "slide" in types and "presentation" in types:
                check(checks, "pptx:content_types", "pass", "content types declare slides and presentation")
            else:
                check(checks, "pptx:content_types", "fail", "content types missing slide/presentation")
        except Exception as e:
            check(checks, "pptx:open", "fail", f"cannot read PPTX: {e}")
    # pdf + previews
    pdf = out / "deck.pdf"
    if not pdf.is_file():
        check(checks, "pdf:exists", "warn", "missing deck.pdf")
    else:
        pages = pdf_pages(str(pdf))
        if pages is None:
            check(checks, "pdf:pages", "warn", "could not read PDF page count")
        elif pages != len(slides):
            check(checks, "pdf:pages", "fail",
                  f"PDF has {pages} pages, spec has {len(slides)}")
        else:
            check(checks, "pdf:pages", "pass", f"PDF page count matches ({pages})")
        text = pdf_text(str(pdf))
        if text is None:
            check(checks, "pdf:text", "warn", "pdftotext unavailable")
        else:
            hay = norm_text(text)
            titles = [norm_text(s.get("title", "")) for s in slides if s.get("title")]
            titles = [t for t in titles if len(t) >= 4][:10]
            hits = sum(1 for t in titles if t in hay)
            if titles and hits >= max(1, len(titles) // 2):
                check(checks, "pdf:text", "pass",
                      f"PDF text extractable; {hits}/{len(titles)} sampled titles found")
            else:
                check(checks, "pdf:text", "warn",
                      f"only {hits}/{len(titles)} sampled titles found in PDF text")
    prev_dir = out / "previews"
    prevs = sorted(prev_dir.glob("slide-*.png")) if prev_dir.is_dir() else []
    if len(prevs) < len(slides):
        check(checks, "previews:count", "warn",
              f"{len(prevs)} preview images for {len(slides)} slides")
    else:
        check(checks, "previews:count", "pass", f"{len(prevs)} slide previews")
    # template compliance
    render = read_json(out / "render_report.json") if (out / "render_report.json").is_file() else {}
    tinfo = render.get("template") or {}
    if (spec.get("template") or {}).get("path"):
        if tinfo.get("error"):
            check(checks, "template:read", "warn", f"template not read: {tinfo['error']}")
        elif tinfo.get("colors") and tinfo.get("minor_font"):
            check(checks, "template:inherited", "pass",
                  f"theme colors and font inherited ({tinfo.get('minor_font')})")
        else:
            check(checks, "template:inherited", "warn",
                  "template read but colors/fonts incomplete")
        if render.get("slide_size_in") and tinfo.get("width_in"):
            same = abs(render["slide_size_in"][0] - tinfo["width_in"]) < 0.02
            check(checks, "template:size", "pass" if same else "fail",
                  f"deck {render['slide_size_in']} vs template {tinfo.get('width_in')}x{tinfo.get('height_in')}")
    else:
        check(checks, "template:provided", "warn",
              "no template provided; using the deck default theme")
    for w in render.get("warnings", []):
        check(checks, "render:" + str(len(checks)), "warn", w)

    # ---- evidence resolution, numbers and figures against the extracted sources ----
    docs = {}
    if sources:
        for d in sources.get("documents", []):
            docs[str(d.get("name"))] = d

    def find_doc(name):
        if name is None:
            return None
        name = str(name)
        if name in docs:
            return docs[name]
        for k, d in docs.items():
            if os.path.basename(k) == os.path.basename(name):
                return d
        return None

    def doc_text(name, page=None):
        d = find_doc(name)
        if d is None:
            return None
        parts = []
        for b in d.get("blocks", []):
            if page is None or int(b.get("page") or 0) == int(page):
                parts.append(str(b.get("text") or ""))
        for t in d.get("tables", []):
            if page is None or int(t.get("page") or 0) == int(page):
                for row in t.get("rows", []):
                    parts.append(" ".join(str(c) for c in row))
        for c in d.get("captions", []):
            if page is None or int(c.get("page") or 0) == int(page):
                parts.append(str(c.get("text") or ""))
        return "\n".join(parts)

    def pages_of(name):
        d = find_doc(name)
        if d is None:
            return []
        return sorted({int(p.get("page") or 0) for p in d.get("pages", []) if p.get("page")})

    def locate_quote(quote, doc_name, prefer_page=None):
        """Return (status, page, pages_searched). status: exact|other_page|missing."""
        if not quote:
            return ("none", None, 0)
        doc = find_doc(doc_name)
        if doc is None:
            return ("no_doc", None, 0)
        pages = pages_of(doc_name)
        if prefer_page is not None:
            txt = doc_text(doc_name, prefer_page)
            if txt is not None and contains_quote(norm_text(txt), quote):
                return ("exact", int(prefer_page), 1)
        hits = []
        for p in pages:
            txt = doc_text(doc_name, p)
            if txt is not None and contains_quote(norm_text(txt), quote):
                hits.append(p)
        if hits:
            return ("other_page", hits[0], len(pages))
        return ("missing", None, len(pages))

    def locate_number(token, doc_name=None, prefer_page=None):
        """Pages (per document) on which the numeric token appears."""
        variants = {str(token)}
        try:
            val = float(str(token).replace(",", ""))
            variants.add("%g" % val)
            if abs(val) < 1:
                variants.add("%.1f" % val)
                variants.add("%.2f" % val)
        except Exception:
            pass
        out = []
        docs_iter = [find_doc(doc_name)] if doc_name and find_doc(doc_name) else list(docs.values())
        for d in docs_iter:
            name = str(d.get("name"))
            for p in pages_of(name):
                txt = doc_text(name, p)
                if not txt:
                    continue
                hay = norm_text(txt)
                for v in variants:
                    if re.search(r"(?<![\d.])" + re.escape(v) + r"(?![\d])", hay):
                        out.append({"doc": name, "page": p, "token": v})
                        break
        if prefer_page is not None:
            out.sort(key=lambda x: (0 if (x["page"] == int(prefer_page) and
                                          (doc_name is None or x["doc"] == str(doc_name))) else 1,
                                    x["page"]))
        return out

    evidence_slides = []
    if sources is None:
        check(checks, "evidence:quote", "warn",
              "no sources.json; quote/number verification skipped")
        check(checks, "figures:verified", "warn",
              "no sources.json; figure caption verification skipped")
        check(checks, "evidence:map", "warn", "no sources.json; evidence map is spec-only")
    else:
        quote_ok, quote_bad, quote_other = 0, [], []
        all_numbers = []
        for s in slides:
            src = s.get("source") or {}
            srcs = [src] + [x for x in (s.get("sources") or []) if isinstance(x, dict)]
            q = src.get("quote")
            entry = {
                "slide_id": s.get("id"), "role": s.get("role"), "title": s.get("title"),
                "claim": s.get("claim"),
                "source": {"doc": src.get("doc"), "page": src.get("page"),
                           "block": src.get("block"), "quote": q},
                "sources": srcs,
                "quote_status": "none", "quote_page": None,
                "numbers": [], "figures": [], "citations": [],
            }
            q_statuses = []
            for si, sx in enumerate(srcs):
                qq = sx.get("quote")
                if not qq:
                    continue
                status, page, searched = locate_quote(qq, sx.get("doc"), sx.get("page"))
                q_statuses.append({"page": sx.get("page"), "status": status, "found_page": page})
                if si == 0:
                    entry["quote_status"], entry["quote_page"] = status, page
                    entry["pages_searched"] = searched
                if status == "exact":
                    quote_ok += 1
                elif status == "other_page":
                    quote_other.append(f"{s.get('id')}: cited p{sx.get('page')}, found p{page}")
                else:
                    quote_bad.append(f"{s.get('id')}: quote not found in {sx.get('doc')}")
            entry["quote_statuses"] = q_statuses
            # numeric tokens on content slides (title/section/closing are framing pages)
            blob = ""
            if s.get("layout") not in META_LAYOUTS:
                blob = " ".join([str(s.get("title") or ""), str(s.get("claim") or "")]
                                + [str(b) for b in (s.get("bullets") or [])]
                                + [str(b) for b in (s.get("left_bullets") or [])]
                                + [str(b) for b in (s.get("right_bullets") or [])])
            for m in re.finditer(r"(?:(?<![\w.])-)?\d+(?:[.,]\d+)?", blob):
                tok = m.group(0)
                if re.search(r"(?:figure|fig\.?|table|图|表)\s*\d+", blob[max(0, m.start() - 12):m.end()], re.I):
                    entry["citations"].append({"token": tok, "kind": "figure_label"})
                    continue
                hits = locate_number(tok, None, None)
                cited = [(x.get("doc"), x.get("page")) for x in srcs if x.get("page")]
                entry["numbers"].append({"token": tok, "found": bool(hits),
                                         "locations": hits[:4], "cited": cited})
                all_numbers.append((s.get("id"), tok, bool(hits), hits[:6], cited))
            # figures + captions + labels
            for f in (s.get("figures") or []):
                fsrc = f.get("source") or {}
                cap = f.get("caption") or fsrc.get("caption")
                cap_status, cap_page, _ = locate_quote(cap, fsrc.get("doc"), fsrc.get("page")) if cap and fsrc.get("doc") else ("none", None, 0)
                entry["figures"].append({
                    "path": f.get("path"), "label": f.get("label"),
                    "caption": cap, "doc": fsrc.get("doc"), "page": fsrc.get("page"),
                    "caption_status": cap_status, "caption_page": cap_page,
                })
            evidence_slides.append(entry)
        if not quote_ok and not quote_bad and not quote_other:
            check(checks, "evidence:quote", "warn", "no slide carries a source quote")
        elif quote_bad:
            check(checks, "evidence:quote", "fail", f"{len(quote_bad)} quote(s) not found: {quote_bad[:5]}")
        elif quote_other:
            check(checks, "evidence:page", "fail",
                  f"{len(quote_other)} quote(s) exist but on another page: {quote_other[:5]}")
        else:
            check(checks, "evidence:quote", "pass",
                  f"{quote_ok}/{quote_ok} quotes resolve verbatim on the cited page")
        # numeric integrity: every number must exist somewhere in the materials
        missing = [f"{sid}:{tok}" for sid, tok, found, _, _ in all_numbers if not found]
        wrong_page = []
        for sid, tok, found, hits, cited in all_numbers:
            if hits and cited:
                same = any(any(str(h.get("doc")) == str(d) and int(h.get("page") or -1) == int(p)
                               for h in hits) for d, p in cited)
                if not same:
                    cp = ",".join(f"p{p}" for _, p in cited)
                    wrong_page.append(f"{sid}:{tok} (found p{hits[0].get('page')}, cited {cp})")
        if not all_numbers:
            check(checks, "numbers:source", "warn", "no numeric tokens on slides")
        elif missing:
            check(checks, "numbers:source", "warn",
                  f"{len(missing)} numeric token(s) not found in materials: {missing[:8]}")
        elif wrong_page:
            check(checks, "numbers:page", "warn",
                  f"{len(wrong_page)} number(s) found on a different page than cited: {wrong_page[:5]}")
        else:
            check(checks, "numbers:source", "pass",
                  f"{len(all_numbers)} numeric tokens resolve to the materials on the cited page")
        # figure files, captions, labels
        fig_n, fig_missing, fig_unverified, fig_badcap = 0, [], [], []
        spec_dir = Path(args.spec).resolve().parent
        all_caption_labels = set()
        for d in docs.values():
            for c in d.get("captions") or []:
                if c.get("number"):
                    kind = "table" if c.get("kind") == "table" else "figure"
                    all_caption_labels.add(f"{kind}:{str(c['number']).lower()}")
        inserted_labels = set()
        for s in slides:
            for f in (s.get("figures") or []):
                fig_n += 1
                p = f.get("path")
                if not p:
                    fig_missing.append(f"{s.get('id')}: no path")
                    continue
                fp = Path(p) if os.path.isabs(p) else spec_dir / p
                if not fp.is_file():
                    fig_missing.append(f"{s.get('id')}: {p}")
                    continue
                lab = str(f.get("label") or "").lower()
                m = re.match(r"(figure|table|fig|图|表)\s*([0-9]+[a-z]?)", lab)
                if m:
                    kind = "table" if m.group(1) in ("table", "表") else "figure"
                    inserted_labels.add(f"{kind}:{m.group(2)}")
                fsrc = f.get("source") or {}
                cap = fsrc.get("caption") or f.get("caption")
                doc = fsrc.get("doc")
                if cap and doc:
                    txt = doc_text(doc, fsrc.get("page"))
                    if txt is None or not contains_quote(norm_text(txt), cap):
                        fig_unverified.append(f"{s.get('id')}: caption not on cited page")
                    elif not str(cap).strip():
                        fig_badcap.append(f"{s.get('id')}: empty caption")
                else:
                    fig_unverified.append(f"{s.get('id')}: no doc/caption source")
        if not fig_n:
            check(checks, "figures:verified", "pass", "no figures used (text-only deck)")
        elif fig_missing:
            check(checks, "figures:verified", "fail", f"missing figure files: {fig_missing[:5]}")
        elif fig_unverified:
            check(checks, "figures:verified", "warn",
                  f"figure caption provenance incomplete: {fig_unverified[:5]}")
        else:
            check(checks, "figures:verified", "pass",
                  f"{fig_n}/{fig_n} figure captions resolve to sources")
        # citations in slide text must correspond to a real caption / inserted figure
        bad_cites = []
        for s in slides:
            blob = " ".join([str(s.get("title") or ""), str(s.get("claim") or "")]
                            + [str(b) for b in (s.get("bullets") or [])])
            for m in re.finditer(r"(fig(?:ure)?\.?|table|图|表)\s*([0-9]+[a-z]?)", blob, re.I):
                kind = "table" if m.group(1).lower() in ("table", "表") else "figure"
                key = f"{kind}:{m.group(2).lower()}"
                if docs and key not in all_caption_labels:
                    bad_cites.append(f"{s.get('id')}: {m.group(0)} not in paper captions")
                elif key not in inserted_labels:
                    bad_cites.append(f"{s.get('id')}: {m.group(0)} cited but no matching figure on any slide")
        if bad_cites:
            check(checks, "citations:match", "warn", f"{len(bad_cites)} citation(s) need attention: {bad_cites[:6]}")
        elif fig_n:
            check(checks, "citations:match", "pass", "all figure/table citations match captions and inserted figures")
        # write the full page-level evidence map
        emap = {
            "case_id": (contract or {}).get("case_id") if isinstance(contract, dict) else None,
            "created_at": __import__("datetime").datetime.now(
                __import__("datetime").timezone.utc).isoformat(timespec="seconds"),
            "policy": "Each slide names a source document/page and a verbatim quote; "
                      "numbers are located in the source; figures carry their original caption.",
            "slides": evidence_slides,
            "counts": {
                "slides": len(slides),
                "slides_with_quote": sum(1 for e in evidence_slides if e["quote_status"] != "none"),
                "quotes_verified": quote_ok, "quotes_missing": len(quote_bad),
                "quotes_wrong_page": len(quote_other),
                "numeric_tokens": len(all_numbers),
                "numbers_unverified": len(missing),
                "figures": fig_n,
            },
        }
        try:
            write_json(out / "evidence_map.json", emap)
            check(checks, "evidence:map", "pass",
                  f"evidence_map.json written ({len(evidence_slides)} slides)")
        except Exception as e:
            check(checks, "evidence:map", "warn", f"cannot write evidence map: {e}")

    # pptx opens in a real library and keeps notes/size
    try:
        from pptx import Presentation  # type: ignore
        try:
            prs = Presentation(str(pptx))
            notes_ok = sum(1 for s in prs.slides
                           if s.has_notes_slide and s.notes_slide.notes_text_frame.text.strip())
            check(checks, "pptx:python_pptx_open", "pass",
                  f"python-pptx opens {len(prs.slides)} slides, {notes_ok} with notes")
            if tinfo.get("width_in"):
                got = float(prs.slide_width) / 914400.0
                same = abs(got - float(tinfo["width_in"])) < 0.05
                check(checks, "pptx:slide_size", "pass" if same else "fail",
                      f"PPTX {got:.3f}in vs template {tinfo.get('width_in')}in")
        except Exception as e:
            check(checks, "pptx:python_pptx_open", "fail", f"python-pptx cannot open deck: {e}")
    except Exception:
        check(checks, "pptx:python_pptx_open", "warn", "python-pptx not installed; open check skipped")
    tu = render.get("template_used") or {}
    if tu.get("layouts"):
        if len(tu["layouts"]) == len(slides):
            check(checks, "template:placeholders", "pass",
                  f"{len(tu['layouts'])} slides placed on template layouts ({tu.get('mode')})")
        else:
            check(checks, "template:placeholders", "warn",
                  f"{len(tu['layouts'])} layout records vs {len(slides)} slides")
    elif (spec.get("template") or {}).get("path"):
        check(checks, "template:placeholders", "warn",
              "template given but slides were not placed on its layouts")

    # ---- explicit case output contract ----
    if contract:
        want_slides = None
        for k in ("slides", "slide_count", "slides_required"):
            v = contract.get(k)
            if isinstance(v, int) and not isinstance(v, bool):
                want_slides = v
                break
        limit = None
        for k in ("max_slides", "slide_limit", "slides_max"):
            v = contract.get(k)
            if isinstance(v, int) and not isinstance(v, bool):
                limit = v
                break
        if limit is not None and len(slides) > limit:
            check(checks, "contract:slide_limit", "fail",
                  f"{len(slides)} slides exceeds the contract limit {limit}")
        elif limit is not None:
            check(checks, "contract:slide_limit", "pass",
                  f"{len(slides)} slides within the contract limit {limit}")
        if want_slides is not None:
            status = "pass" if len(slides) == want_slides else "warn"
            check(checks, "contract:slide_count", status,
                  f"deck has {len(slides)} slides, contract declares {want_slides}")
        if contract.get("notes") is True:
            missing = [s.get("id") for s in slides if not str(s.get("notes", "")).strip()]
            check(checks, "contract:notes", "pass" if not missing else "warn",
                  "every slide has notes" if not missing else f"slides missing notes: {missing}")
        fmt = str(contract.get("format") or "").lower()
        if fmt:
            need = [x.strip() for x in re.split(r"[+,/| ]+", fmt) if x.strip()]
            have = []
            if (out / "deck.pptx").is_file():
                have.append("pptx")
            if (out / "deck.pdf").is_file():
                have.append("pdf")
            missing = [x for x in need if x in ("pptx", "pdf") and x not in have]
            check(checks, "contract:format", "pass" if not missing else "fail",
                  f"format {fmt}: {have}" if not missing else f"missing outputs: {missing}")
        if contract.get("evidence_map") is True:
            check(checks, "contract:evidence_map",
                  "pass" if (out / "evidence_map.json").is_file() else "fail",
                  "evidence_map.json present" if (out / "evidence_map.json").is_file()
                  else "evidence_map.json missing")
        if contract.get("previews") is True:
            prevs = len(list((out / "previews").glob("slide-*.png"))) if (out / "previews").is_dir() else 0
            check(checks, "contract:previews", "pass" if prevs >= len(slides) else "warn",
                  f"{prevs} previews for {len(slides)} slides")

    # ---- case-level constraints (audience / duration / slide limit) ----
    try:
        case_obj = read_json(args.case) if args.case and os.path.isfile(args.case) else {}
        from common import find_key_paths as _fkp
        def _first(names):
            for _, v in _fkp(case_obj, names):
                if isinstance(v, (str, int, float)) and str(v).strip():
                    return v
            return None
        c_duration = _first(["duration_min", "minutes", "talk_length_min", "time_limit_min", "duration"])
        c_aud = _first(["audience", "target_audience", "listeners"])
        c_limit = _first(["max_slides", "slide_limit", "slides_max", "page_limit"])
        if c_limit is not None:
            try:
                lim = int(c_limit)
                check(checks, "case:slide_limit", "pass" if len(slides) <= lim else "fail",
                      f"{len(slides)} slides vs case limit {lim}")
            except Exception:
                pass
        if c_duration is not None:
            try:
                want = float(c_duration) * 60
                got = sum(float(s.get("timing_s") or 0) for s in slides)
                if got:
                    check(checks, "case:duration", "pass" if 0.7 * want <= got <= 1.3 * want else "warn",
                          f"timing {got:.0f}s vs case duration {want:.0f}s")
            except Exception:
                pass
        if c_aud and not str(spec.get("audience") or "").strip():
            check(checks, "case:audience", "warn", f"case names audience {c_aud!r}; spec has none")
    except Exception:
        pass
    # notes on every slide (the rubric asks for speaker notes)
    no_notes_all = [s.get("id") for s in slides if not str(s.get("notes") or "").strip()]
    if no_notes_all:
        check(checks, "notes:all_slides", "warn",
              f"slides without notes: {no_notes_all[:8]}")
    else:
        check(checks, "notes:all_slides", "pass", "every slide has speaker notes")

    # ---- notes must not repeat the slide body (hard gate) ----
    def _nwords(text):
        return set(re.findall(r"[\w\u4e00-\u9fff]+", str(text or "").lower()))

    copy_notes = []
    for s in slides:
        body = " ".join([str(s.get("title") or ""), str(s.get("claim") or "")]
                        + [str(b) for b in (s.get("bullets") or [])])
        bw, nw = _nwords(body), _nwords(s.get("notes") or "")
        if not bw or not nw:
            continue
        inter = len(bw & nw)
        cont = inter / len(bw)
        jac = inter / len(bw | nw)
        title_n = norm_text(s.get("title") or "")
        title_verbatim = bool(title_n) and len(title_n) >= 12 and title_n in norm_text(s.get("notes") or "")
        if (cont >= 0.85 and jac >= 0.55) or title_verbatim:
            copy_notes.append({"slide": s.get("id"), "containment": round(cont, 2),
                               "jaccard": round(jac, 2), "title_verbatim": title_verbatim})
    check(checks, "notes:distinct", "fail" if copy_notes else "pass",
          f"speaker notes copy the slide body: {copy_notes[:6]}" if copy_notes else
          "speaker notes add transitions/evidence pointers and do not copy the slide body")

    # ---- template compliance measured on the real deck ----
    tpl_audit = read_json(args.template_audit) if args.template_audit and os.path.isfile(args.template_audit) else None
    final_audit = None
    if pptx.is_file():
        try:
            from audit_deck import pptx_audit
            final_audit = pptx_audit(pptx)
            write_json(out / "audit_final.json", final_audit)
            if tpl_audit:
                t_checks = (final_audit.get("template_comparison") or {}).get("checks")
                if t_checks is None:
                    # build the comparison here
                    same_size = final_audit.get("slide_size_in") and tpl_audit.get("slide_size_in") and all(
                        abs(x - y) < 0.02 for x, y in zip(final_audit["slide_size_in"], tpl_audit["slide_size_in"]))
                    t_hash = (tpl_audit.get("theme") or {}).get("sha256")
                    d_hash = (final_audit.get("theme") or {}).get("sha256")
                    t_layouts = {l["name"] for l in tpl_audit.get("layouts") or []}
                    used = {s.get("layout") for s in final_audit.get("slides") or [] if s.get("layout")}
                    missing = sorted(x for x in used if x not in t_layouts)
                    t_checks = [
                        {"check": "slide_size", "status": "pass" if same_size else "fail",
                         "detail": f"{final_audit.get('slide_size_in')} vs template {tpl_audit.get('slide_size_in')}"},
                        {"check": "theme_unchanged", "status": "pass" if t_hash and t_hash == d_hash else "warn",
                         "detail": "theme part identical" if t_hash == d_hash else "theme differs from template"},
                        {"check": "layouts_from_template",
                         "status": ("pass" if (not missing and used) else
                                    ("warn" if not used else "fail")),
                         "detail": (f"used layouts {sorted(used)}; missing from template: {missing}"
                                    if used else
                                    "no template layout was used (stdlib fallback built a standalone deck)")},
                    ]
                    t_hash_map = tpl_audit.get("master_layout_hashes") or {}
                    d_hash_map = final_audit.get("master_layout_hashes") or {}
                    changed = sorted(k for k, v in t_hash_map.items() if d_hash_map.get(k) != v)
                    t_checks.append({"check": "master_layout_chain",
                                     "status": "pass" if not changed else "warn",
                                     "detail": ("every master/layout part is byte-identical to the template"
                                                if not changed else
                                                f"{len(changed)} template master/layout part(s) differ: {changed[:5]}")})
                for tc in t_checks:
                    check(checks, "template:" + tc["check"], tc["status"], tc["detail"])
                if not (final_audit.get("template_comparison") or {}).get("checks"):
                    final_audit["template_comparison"] = {"checks": t_checks}
                    write_json(out / "audit_final.json", final_audit)
        except Exception as e:
            check(checks, "template:audit", "warn", f"final deck audit failed: {type(e).__name__}: {e}")

    # ---- starting-deck adaptation diff ----
    start_audit = read_json(args.starting_audit) if args.starting_audit and os.path.isfile(args.starting_audit) else None
    if start_audit and final_audit:
        try:
            from audit_deck import compare as _cmp
            diff = _cmp(start_audit, final_audit)
            write_json(out / "deck_diff.json", diff)
            check(checks, "starter:diff", "pass",
                  f"starting deck {diff['old_slides']} -> {diff['new_slides']} slides; "
                  f"modified {diff['modified']}, added {diff['added']}, removed {diff['removed']}, "
                  f"unchanged {diff['unchanged']}")
            if diff["new_slides"] == 0:
                check(checks, "starter:nonempty", "fail", "adapted deck has no slides")
        except Exception as e:
            check(checks, "starter:diff", "warn", f"cannot diff starting deck: {e}")

    # ---- render QA results are part of the gate ----
    rqa_path = out / "render_qa.json"
    if rqa_path.is_file():
        try:
            rqa = read_json(rqa_path)
            for rc in rqa.get("checks") or []:
                if rc.get("status") in ("fail", "warn"):
                    check(checks, "renderqa:" + str(rc.get("id")), rc["status"], rc.get("detail", ""))
                elif rc.get("status") == "pass":
                    check(checks, "renderqa:" + str(rc.get("id")), "pass", rc.get("detail", ""))
            metrics = rqa.get("metrics") or {}
            write_json(out / "render_summary.json", {
                "renderer": rqa.get("renderer"),
                "pdf_pages": metrics.get("pdf_pages"),
                "fonts_used": metrics.get("fonts_used"),
                "fonts_missing": metrics.get("fonts_missing"),
                "pdf_fonts": metrics.get("pdf_fonts"),
                "geometry_issues": metrics.get("geometry_issues"),
                "image_issues": metrics.get("image_issues"),
                "pages": metrics.get("pages"),
            })
        except Exception as e:
            check(checks, "renderqa:read", "warn", f"cannot read render_qa.json: {e}")
    else:
        check(checks, "renderqa:present", "warn", "render_qa.json missing (export QA not run)")

    # ---- content-organisation plan and Q&A artifacts ----
    if args.work:
        work = Path(args.work)
        need = {"talk_contract.json": "talk contract",
                "audience_model.json": "audience model",
                "narrative_plan.json": "narrative plan",
                "claim_ledger.json": "claim ledger",
                "qa_bank.json": "Q&A bank",
                "selection_audit.json": "selection audit",
                "consistency_report.json": "consistency report"}
        missing = [k for k in need if not (work / k).is_file()]
        check(checks, "plan:artifacts", "fail" if missing else "pass",
              f"missing plan artifacts: {missing}" if missing else
              "talk contract, audience model, narrative plan, claim ledger, Q&A bank, "
              "selection audit and consistency report present")
        try:
            tc = read_json(work / "talk_contract.json") if (work / "talk_contract.json").is_file() else {}
            plan = read_json(work / "talk_plan.json") if (work / "talk_plan.json").is_file() else {}
            ledger = read_json(work / "claim_ledger.json") if (work / "claim_ledger.json").is_file() else {}
            qab = read_json(work / "qa_bank.json") if (work / "qa_bank.json").is_file() else {}
            audit = read_json(work / "selection_audit.json") if (work / "selection_audit.json").is_file() else {}
            cons = read_json(work / "consistency_report.json") if (
                work / "consistency_report.json").is_file() else {}
            # goal / audience / time / slide budget are explicit
            core = [k for k in ("goal", "audience", "duration_min", "slides_target", "talk_type")
                    if not tc.get(k)]
            check(checks, "plan:contract_fields", "fail" if core else "pass",
                  f"talk contract missing: {core}" if core else
                  f"goal/audience/time/slide budget explicit ({tc.get('talk_type')}, "
                  f"{tc.get('duration_min')} min, {tc.get('slides_target')} slides)")
            # stage slides in the plan must equal the spec
            plan_stage = plan.get("stage_slides") or []
            check(checks, "plan:stage_count",
                  "pass" if len(plan_stage) == len(slides) else "warn",
                  f"plan has {len(plan_stage)} stage slides; spec has {len(slides)} "
                  f"(an edited spec may intentionally differ)")
            target = tc.get("slides_target")
            if isinstance(target, int):
                check(checks, "plan:target_count",
                      "pass" if len(slides) == target else "warn",
                      f"{len(slides)} stage slides vs planned target {target}")
            # evidence strength on every result claim
            led = [x for x in (ledger.get("entries") or []) if x.get("status") == "stage"]
            weak = [x["id"] for x in led if not x.get("strength")]
            check(checks, "plan:ledger", "pass" if led and not weak else "warn",
                  f"{len(led)} stage claims in the ledger" if led and not weak else
                  f"ledger entries missing strength/source: {weak[:8]}")
            # Q&A must include answers, evidence or explicit not-stated, and backup refs
            qs = qab.get("questions") or []
            check(checks, "qa:count", "pass" if len(qs) >= 5 else "warn",
                  f"{len(qs)} predicted questions")
            no_pts = [q.get("id") for q in qs if not (q.get("answer_points") or [])]
            check(checks, "qa:answer_points", "fail" if no_pts else "pass",
                  f"questions with no answer points: {no_pts}" if no_pts else
                  "every predicted question has answer points")
            no_ev = []
            for q in qs:
                txt = " ".join(q.get("answer_points") or []).lower()
                if not (q.get("evidence") or "not stated" in txt or "does not state" in txt
                        or "does not make" in txt or "silent" in txt):
                    no_ev.append(q.get("id"))
            check(checks, "qa:evidence", "warn" if no_ev else "pass",
                  f"answers without evidence or explicit not-stated wording: {no_ev}" if no_ev else
                  "every answer is sourced or explicitly marked not stated")
            # Q&A locators must resolve to a real doc/page/quote
            bad_loc = []
            for q in qs:
                for e in q.get("evidence") or []:
                    if not isinstance(e, dict) or not e.get("doc") or e.get("page") in (None, "") \
                            or not str(e.get("quote") or "").strip():
                        bad_loc.append({"q": q.get("id"), "reason": "incomplete locator"})
                        break
                    st, _pg, _n = locate_quote(e.get("quote"), e.get("doc"), e.get("page"))
                    if st in ("missing", "no_doc"):
                        bad_loc.append({"q": q.get("id"), "reason": f"quote {st}",
                                        "doc": e.get("doc"), "page": e.get("page")})
                        break
            check(checks, "qa:evidence_located", "fail" if bad_loc else "pass",
                  f"Q&A evidence locators that do not resolve: {bad_loc[:6]}" if bad_loc else
                  f"{len(qs)} Q&A entries carry resolvable doc/page/quote locators")
            # Q&A must cite a real stage slide and/or a real backup page
            spec_ids = {s.get("id") for s in slides}
            bspec_path = Path(args.backup_spec) if args.backup_spec else None
            bid_set = set()
            if bspec_path and bspec_path.is_file():
                try:
                    bid_set = {b.get("id") for b in (read_json(bspec_path).get("slides") or [])}
                except Exception:
                    bid_set = set()
            bad_refs = []
            for q in qs:
                cites = [c for c in (q.get("cite_slides") or []) if c]
                missing = [c for c in cites if c not in spec_ids]
                if missing or (not cites and not q.get("backup_slide")):
                    bad_refs.append({"q": q.get("id"), "missing": missing, "cites": cites})
                if q.get("backup_slide") and bid_set and q["backup_slide"] not in bid_set:
                    bad_refs.append({"q": q.get("id"), "missing_backup": q["backup_slide"]})
            check(checks, "qa:cite_slides", "fail" if bad_refs else "pass",
                  f"Q&A slide references that do not resolve: {bad_refs[:6]}" if bad_refs else
                  "every predicted question cites a real stage slide and/or backup page")

            # every content slide must carry exactly one claim-like, sourced title
            STOP = {"the", "a", "an", "of", "and", "or", "in", "on", "to", "for", "with", "by",
                    "is", "are", "was", "were", "be", "been", "this", "that", "these", "those",
                    "we", "our", "it", "its", "as", "at", "from", "than", "into", "not", "no"}
            content_roles = {"question", "background", "aims", "method", "result",
                             "limitations", "conclusion"}
            bad_claim = []
            seen_titles = {}
            for s in slides:
                if s.get("role") not in content_roles:
                    continue
                title = norm_text(s.get("title") or "")
                if not title:
                    bad_claim.append({"slide": s.get("id"), "reason": "empty title"})
                    continue
                if re.fullmatch(r"(methods?|results?|background|introduction|conclusions?|"
                                r"limitations?|discussion|questions?|q&a)", title):
                    bad_claim.append({"slide": s.get("id"), "reason": "bare section label"})
                latin = re.findall(r"[A-Za-z][A-Za-z\-]{2,}", title)
                cjk = len(re.findall(r"[\u4e00-\u9fff]", title))
                if len(latin) < 4 and cjk < 8:
                    bad_claim.append({"slide": s.get("id"), "reason": "title is not a claim sentence"})
                if title in seen_titles:
                    if s.get("role") != "conclusion":
                        bad_claim.append({"slide": s.get("id"), "reason": "duplicate claim title",
                                          "first_seen": seen_titles[title]})
                seen_titles[title] = s.get("id")
                quote = norm_text((s.get("source") or {}).get("quote") or "")
                if not quote:
                    bad_claim.append({"slide": s.get("id"), "reason": "no source quote"})
                else:
                    probe = title
                    if s.get("strength") == "not_stated":
                        probe = " ".join([str(s.get("claim") or "")]
                                         + [str(b) for b in (s.get("bullets") or [])])
                        probe = norm_text(probe)
                    core = re.sub(r"^(take[- ]?home|open question|bottom line)\s*:?\s*", "", probe)
                    direct = bool(core) and (core[:60] in quote or probe[:60] in quote)
                    nums = re.findall(r"\d+(?:\.\d+)?", probe)
                    qnums = set(re.findall(r"\d+(?:\.\d+)?", quote))
                    numeric_ok = bool(nums) and all(n in qnums for n in nums)
                    tw = {w for w in re.findall(r"[\w\u4e00-\u9fff]+", core) if w not in STOP}
                    qw = set(re.findall(r"[\w\u4e00-\u9fff]+", quote))
                    overlap_ok = bool(tw) and len(tw & qw) / len(tw) >= 0.5
                    if not (direct or numeric_ok or overlap_ok):
                        bad_claim.append({"slide": s.get("id"),
                                          "reason": "title/claim not grounded in its source quote"})
            check(checks, "plan:claim_per_slide", "fail" if bad_claim else "pass",
                  f"content slides that do not carry one sourced claim: {bad_claim[:8]}" if bad_claim else
                  f"{len(seen_titles)} content slides each carry one claim-like, source-grounded title")
            # selection audit explains what was cut
            cuts = audit.get("cut") or []
            check(checks, "plan:selection_audit", "pass" if audit and cuts else "warn",
                  f"{len(cuts)} cut candidate(s) recorded with a reason" if cuts else
                  "selection audit has no cut list")
            if cons:
                st = cons.get("overall")
                check(checks, "plan:consistency",
                      "fail" if st == "fail" else ("warn" if st == "warn" else "pass"),
                      f"plan consistency {st}: " + ", ".join(
                          c["id"] for c in (cons.get("checks") or [])
                          if c.get("status") in ("fail", "warn"))[:300])
        except Exception as e:
            check(checks, "plan:read", "warn", f"cannot read plan artifacts: {type(e).__name__}: {e}")
        # backup deck consistency
        if args.backup_spec and os.path.isfile(args.backup_spec):
            try:
                bspec = read_json(args.backup_spec)
                bdir = out / "backup"
                bn = len(bspec.get("slides") or [])
                bpptx = bdir / "deck.pptx"
                bpdf = bdir / "deck.pdf"
                check(checks, "backup:deck", "pass" if bpptx.is_file() else "warn",
                      f"backup deck present with {bn} backup page(s)" if bpptx.is_file()
                      else "backup spec exists but backup/deck.pptx is missing")
                if bpdf.is_file():
                    bpages = pdf_pages(str(bpdf))
                    check(checks, "backup:pages", "pass" if bpages == bn else "warn",
                          f"backup PDF has {bpages} pages for {bn} backup slides")
                bprevs = list((bdir / "previews").glob("slide-*.png")) if (bdir / "previews").is_dir() else []
                check(checks, "backup:previews", "pass" if len(bprevs) >= bn else "warn",
                      f"{len(bprevs)} backup previews for {bn} pages")
                qa_refs = {q.get("backup_slide") for q in (qab.get("questions") or []) if q.get("backup_slide")}
                bids = {s.get("id") for s in (bspec.get("slides") or [])}
                bad = sorted(x for x in qa_refs if x not in bids)
                check(checks, "backup:qa_refs", "fail" if bad else "pass",
                      f"Q&A refs missing from backup deck: {bad}" if bad else
                      f"{len(qa_refs)} Q&A backup reference(s) resolve to backup slides")
            except Exception as e:
                check(checks, "backup:read", "warn", f"cannot validate backup deck: {type(e).__name__}: {e}")

    fails = [c for c in checks if c["status"] == "fail"]
    warns = [c for c in checks if c["status"] == "warn"]
    report = {"created_at": now_utc_iso(), "spec": os.path.abspath(args.spec),
              "overall": "fail" if fails else ("warn" if warns else "pass"),
              "counts": {"pass": len(checks) - len(fails) - len(warns),
                         "warn": len(warns), "fail": len(fails)},
              "checks": checks}
    ensure_dir(out)
    write_json(out / "checks.json", report)
    print(json.dumps({"overall": report["overall"], "counts": report["counts"],
                      "fails": [c["id"] + ": " + c["detail"] for c in fails],
                      "warns": [c["id"] + ": " + c["detail"] for c in warns][:12]},
                     ensure_ascii=False, indent=2))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
