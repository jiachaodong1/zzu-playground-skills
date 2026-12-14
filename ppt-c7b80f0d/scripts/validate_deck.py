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
            status = "pass" if 0.8 <= ratio <= 1.2 else "warn"
            check(checks, "timing:sum", status,
                  f"slide timings total {total_t:.0f}s vs {duration*60:.0f}s")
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
    no_source = [s.get("id") for s in content if not (s.get("source") or {})]
    if no_source:
        check(checks, "evidence:source", "warn",
              f"content slides without a source pointer (a claim is not evidence): {no_source}")
    else:
        check(checks, "evidence:source", "pass",
              "every content slide carries a source pointer")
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

    if sources is None:
        check(checks, "evidence:quote", "warn",
              "no sources.json; quote/number verification skipped")
        check(checks, "figures:verified", "warn",
              "no sources.json; figure caption verification skipped")
    else:
        quote_checks, quote_bad = 0, []
        for s in slides:
            src = s.get("source") or {}
            q = src.get("quote")
            if not q:
                continue
            quote_checks += 1
            txt = doc_text(src.get("doc"), src.get("page"))
            if txt is None:
                quote_bad.append(f"{s.get('id')}: document not found ({src.get('doc')})")
            elif not contains_quote(norm_text(txt), q):
                quote_bad.append(f"{s.get('id')}: quote not found on p{src.get('page')}")
        if not quote_checks:
            check(checks, "evidence:quote", "warn", "no slide carries a source quote")
        elif quote_bad:
            check(checks, "evidence:quote", "fail",
                  f"{len(quote_bad)}/{quote_checks} quotes not found: {quote_bad[:5]}")
        else:
            check(checks, "evidence:quote", "pass", f"{quote_checks}/{quote_checks} quotes resolve to the source")
        # Every numeric claim must resolve in the cited document/page when that
        # scope is available.  Corpus-wide fallback is only for slides without
        # a resolvable source scope (for example, a title slide).
        all_parts = []
        for d in docs.values():
            for b in d.get("blocks", []):
                all_parts.append(str(b.get("text") or ""))
            for t in d.get("tables", []):
                for row in t.get("rows", []):
                    all_parts.append(" ".join(str(c) for c in row))
            for c in d.get("captions", []):
                all_parts.append(str(c.get("text") or ""))
        global_hay = norm_text("\n".join(all_parts))
        num_re = re.compile(r"(?:(?<![\w.])-)?\d+(?:[.,]\d+)?")
        slide_numbers, missing = [], []
        for s in slides:
            blob = " ".join([str(s.get("title") or ""), str(s.get("claim") or "")]
                            + [str(b) for b in (s.get("bullets") or [])]
                            + [str(b) for b in (s.get("left_bullets") or [])]
                            + [str(b) for b in (s.get("right_bullets") or [])])
            src = s.get("source") or {}
            scope = "all materials (no resolved slide source)"
            hay = global_hay
            if src.get("doc") and find_doc(src.get("doc")) is not None:
                scope_page = src.get("page")
                scoped_text = doc_text(src.get("doc"), scope_page)
                if scoped_text is not None:
                    hay = norm_text(scoped_text)
                    scope = (f"{src.get('doc')} p{scope_page}"
                             if scope_page is not None else f"{src.get('doc')} (all pages)")
            for m in num_re.finditer(blob):
                # Figure/table labels are locators, not standalone data claims.
                prefix = blob[max(0, m.start() - 16):m.start()]
                if re.search(r"(?:figure|fig\.?|table|图|表)\s*$", prefix, re.I):
                    continue
                tok = m.group(0).replace(",", "")
                slide_numbers.append((s.get("id"), tok, scope))
                variants = {tok}
                try:
                    val = float(tok)
                    variants.add(("%g" % val))
                    if abs(val) < 1:
                        variants.add(("%.1f" % val))
                        variants.add(("%.2f" % val))
                except Exception:
                    pass
                found = False
                for v in variants:
                    if re.search(r"(?<![\d.])" + re.escape(v) + r"(?![\d])", hay):
                        found = True
                        break
                if not found:
                    missing.append(f"{s.get('id')}:{tok} (not in {scope})")
        if not slide_numbers:
            check(checks, "numbers:source", "warn", "no numeric tokens on slides")
        elif missing:
            check(checks, "numbers:source", "warn",
                  f"{len(missing)} numeric token(s) not found in their cited scope: {missing[:8]}")
        else:
            check(checks, "numbers:source", "pass",
                  f"{len(slide_numbers)} numeric tokens resolve to the cited page/document where available")
        # figure existence + caption provenance
        fig_n, fig_missing, fig_unverified = 0, [], []
        spec_dir = Path(args.spec).resolve().parent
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
                fsrc = f.get("source") or {}
                cap = fsrc.get("caption") or f.get("caption")
                doc = fsrc.get("doc")
                if cap and doc:
                    txt = doc_text(doc, fsrc.get("page"))
                    if txt is None or not contains_quote(norm_text(txt), cap):
                        fig_unverified.append(f"{s.get('id')}: caption not found")
                else:
                    fig_unverified.append(f"{s.get('id')}: no doc/caption source")
        if not fig_n:
            check(checks, "figures:verified", "pass", "no figures used (text-only deck)")
        elif fig_missing:
            check(checks, "figures:verified", "fail",
                  f"missing figure files: {fig_missing[:5]}")
        elif fig_unverified:
            check(checks, "figures:verified", "warn",
                  f"figure caption provenance incomplete: {fig_unverified[:5]}")
        else:
            check(checks, "figures:verified", "pass",
                  f"{fig_n}/{fig_n} figure captions resolve to sources")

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
