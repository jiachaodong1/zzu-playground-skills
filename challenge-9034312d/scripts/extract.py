"""extract.py - read the actual input materials (never assume content from labels).

* index_sources : inventory + text/table extraction for md/txt/json/csv/tsv/xlsx/
                  docx/pdf, with page numbers and byte hashes
* pdf_pages     : page-by-page text (PyMuPDF or pdftotext)
* pdf_figure    : rebuild a vector region of a PDF page as an editable layered SVG
* scaffold      : heuristic first-pass IR (entities, steps, stages, charts) that the
                  agent must review and correct against the sources
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import zipfile

TEXT_EXT = {".md", ".txt", ".rst", ".json", ".yaml", ".yml", ".tex", ".html", ".htm"}
TABLE_EXT = {".csv", ".tsv", ".xlsx", ".xlsm", ".json"}
DOC_EXT = {".pdf", ".docx", ".pptx", ".xlsx"}


def sha256(path: str, limit=None) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            b = fh.read(1 << 20)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _read_text(path: str, max_chars: int = 200000) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read(max_chars)
    except Exception:
        return ""


def _table_caption(text: str) -> bool:
    return bool(re.match(r"^\s*(?:table|表)\s*\d+[a-z]?\b", str(text or ""), re.I))


def pdf_page_tables(page, page_no: int) -> list:
    """Extract ruled tables and caption-bounded borderless tables with provenance."""
    import pymupdf
    W, H = float(page.rect.width), float(page.rect.height)
    blocks = []
    for raw in page.get_text("dict").get("blocks", []):
        if raw.get("type", 0) != 0:
            continue
        text = "".join(span.get("text", "") for line in raw.get("lines", [])
                       for span in line.get("spans", [])).strip()
        if text:
            blocks.append({"id": f"d1-p{page_no}-b{len(blocks)+1}", "text": text,
                           "bbox": [float(v) for v in raw.get("bbox", [0, 0, 0, 0])]})
    found = []

    def add(table, detection, caption=None, sources=None, clip=None):
        rows = [[("" if c is None else str(c)).strip() for c in row] for row in table.extract()]
        rows = [row for row in rows if any(row)]
        if len(rows) < 3 or sum(sum(bool(c) for c in row) >= 2 for row in rows) < 3:
            return
        found.append({"id": f"d1-p{page_no}-t{len(found)+1}", "page": page_no,
                      "bbox": [round(float(v), 2) for v in getattr(table, "bbox", clip or (0, 0, 0, 0))],
                      "rows": rows, "n_rows": len(rows),
                      "n_cols": max((len(r) for r in rows), default=0), "detection": detection,
                      "caption_id": (caption or {}).get("id"),
                      "source_blocks": [b["id"] for b in (sources or [])]})

    try:
        for table in getattr(page.find_tables(), "tables", []):
            add(table, "lines_default")
    except Exception:
        pass
    for cap in blocks:
        if not _table_caption(cap["text"]):
            continue
        x0, y0, x1, y1 = cap["bbox"]
        right = x0 >= W / 2
        candidates = []
        for block in blocks:
            if block is cap:
                continue
            bx0, by0, bx1, by1 = block["bbox"]
            if by0 < y1 - 1 or by0 > H * .94:
                continue
            if right and bx0 < x0 - 20 or not right and bx0 >= W / 2 - 10:
                continue
            if abs(bx0 - x0) > max(45, W * .12):
                continue
            candidates.append(block)
        candidates.sort(key=lambda b: (b["bbox"][1], b["bbox"][0]))
        selected, previous = [], y1
        for block in candidates:
            if block["bbox"][1] - previous > max(30, 3 * (y1 - y0)) or _table_caption(block["text"]):
                break
            selected.append(block)
            previous = max(previous, block["bbox"][3])
        if len(selected) < 3:
            continue
        clip = (max(0, x0 - 5), y1 + 1, W - 20 if right else W / 2 - 20,
                min(H * .94, selected[-1]["bbox"][3] + 5))
        if clip[2] - clip[0] < 80 or clip[3] - clip[1] < 30:
            continue
        try:
            tables = page.find_tables(clip=pymupdf.Rect(*clip), vertical_strategy="text",
                                      horizontal_strategy="text")
            for table in getattr(tables, "tables", []):
                before = len(found)
                add(table, "text_caption_fallback", cap, selected, clip)
                # Do not duplicate a default table covering the same caption region.
                if len(found) > before:
                    break
        except Exception:
            continue
    return found


def pdf_pages(path: str, max_pages: int = 40) -> list:
    pages = []
    try:
        import pymupdf
        doc = pymupdf.open(path)
        for i, page in enumerate(doc):
            if i >= max_pages:
                break
            try:
                tables = pdf_page_tables(page, i + 1)
            except Exception:
                tables = []
            pages.append({"page": i + 1, "width_pt": round(page.rect.width, 2),
                          "height_pt": round(page.rect.height, 2),
                          "text": page.get_text("text"), "tables": tables})
        return pages
    except Exception:
        pass
    if shutil.which("pdftotext"):
        try:
            out = subprocess.run(["pdftotext", "-layout", "-enc", "UTF-8", path, "-"],
                                 capture_output=True, text=True, timeout=120).stdout
            for i, chunk in enumerate(out.split("\f")):
                if i >= max_pages:
                    break
                pages.append({"page": i + 1, "text": chunk})
        except Exception:
            pass
    return pages


def _xlsx_rows(path: str, max_rows: int = 400) -> list:
    try:
        import sys
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from chartkit import read_xlsx
        rows = read_xlsx(path)
        return [r for r in rows[:max_rows]]
    except Exception:
        return []


def index_sources(paths: list, max_preview: int = 4000) -> dict:
    files = []
    for p in sorted(paths):
        if not os.path.isfile(p):
            continue
        ext = os.path.splitext(p)[1].lower()
        entry = {"path": p, "name": os.path.basename(p), "ext": ext,
                 "size_bytes": os.path.getsize(p), "sha256": sha256(p)[:16]}
        if ext in TEXT_EXT:
            txt = _read_text(p)
            entry["text_chars"] = len(txt)
            entry["preview"] = txt[:max_preview]
        elif ext in (".pdf",):
            pages = pdf_pages(p)
            entry["pages"] = len(pages)
            entry["page_text"] = [{"page": pg["page"], "chars": len(pg.get("text", "")),
                                   "preview": pg.get("text", "")[:1200]} for pg in pages]
            entry["text_chars"] = sum(len(pg.get("text", "")) for pg in pages)
            entry["tables"] = [dict(t, document=entry["name"])
                               for pg in pages for t in (pg.get("tables") or [])]
            entry["table_count"] = len(entry["tables"])
        elif ext in (".docx",):
            try:
                import docx
                d = docx.Document(p)
                txt = "\n".join(par.text for par in d.paragraphs)
                for t in d.tables:
                    for row in t.rows:
                        txt += "\n" + " | ".join(c.text for c in row.cells)
                entry["text_chars"] = len(txt)
                entry["preview"] = txt[:max_preview]
            except Exception as exc:  # noqa: BLE001
                entry["error"] = f"docx: {exc}"
        elif ext in (".xlsx", ".xlsm"):
            rows = _xlsx_rows(p)
            entry["rows"] = len(rows)
            entry["table_preview"] = rows[:40]
        elif ext in (".pptx",):
            try:
                from pptx import Presentation
                pr = Presentation(p)
                txt = []
                for slide in pr.slides:
                    for shp in slide.shapes:
                        if hasattr(shp, "text"):
                            txt.append(shp.text)
                entry["preview"] = "\n".join(txt)[:max_preview]
            except Exception as exc:  # noqa: BLE001
                entry["error"] = f"pptx: {exc}"
        else:
            entry["note"] = "binary or unsupported; not parsed"
        files.append(entry)
    return {"files": files,
            "count": len(files),
            "text_files": sum(1 for f in files if f.get("text_chars")),
            "pdf_files": [f["path"] for f in files if f["ext"] == ".pdf"],
            "table_files": [f["path"] for f in files if f["ext"] in TABLE_EXT],
            "doc_files": [f["path"] for f in files if f["ext"] in DOC_EXT]}


# --------------------------------------------------------------------------- #
# PDF figure -> editable layered SVG
# --------------------------------------------------------------------------- #

def pdf_figure(pdf_path: str, page: int = 1, clip: list | None = None,
               out_svg: str | None = None, out_json: str | None = None,
               title: str = "") -> dict:
    """Extract one page region as an SVG whose text stays real text (editable)."""
    import pymupdf
    doc = pymupdf.open(pdf_path)
    if page < 1 or page > doc.page_count:
        raise ValueError(f"page {page} out of range 1..{doc.page_count}")
    src = doc[page - 1]
    rect = src.rect
    if clip:
        rect = pymupdf.Rect(*[float(v) for v in clip])
        rect = rect & src.rect
    # build a one-page PDF containing only the clipped region
    tmp = pymupdf.open()
    p = tmp.new_page(width=rect.width, height=rect.height)
    p.show_pdf_page(p.rect, doc, page - 1, clip=rect)
    svg_raw = p.get_svg_image(text_as_path=False)
    tmp.close()
    # text spans with positions (for provenance / verification)
    spans = []
    for blk in src.get_text("dict", clip=rect)["blocks"]:
        for ln in blk.get("lines", []):
            for sp in ln.get("spans", []):
                if not sp.get("text", "").strip():
                    continue
                b = sp["bbox"]
                spans.append({"text": sp["text"],
                              "bbox_pt": [round(b[0] - rect.x0, 2), round(b[1] - rect.y0, 2),
                                          round(b[2] - rect.x0, 2), round(b[3] - rect.y0, 2)],
                              "size_pt": round(sp.get("size", 0), 2),
                              "font": sp.get("font", ""),
                              "color": "#%06x" % (int(sp.get("color", 0)) & 0xFFFFFF)})
    info = {"source_pdf": os.path.abspath(pdf_path), "page": page,
            "clip_pt": [round(v, 2) for v in (rect.x0, rect.y0, rect.x1, rect.y1)],
            "size_mm": [round(rect.width / 72 * 25.4, 2), round(rect.height / 72 * 25.4, 2)],
            "text_spans": spans, "text_count": len(spans)}
    if out_json:
        with open(out_json, "w", encoding="utf-8") as fh:
            json.dump(info, fh, ensure_ascii=False, indent=2)
    if out_svg:
        _normalise_extracted_svg(svg_raw, out_svg, rect.width / 72 * 25.4,
                                 rect.height / 72 * 25.4, info)
    return info


def _normalise_extracted_svg(svg_raw: str, out_svg: str, w_mm: float, h_mm: float,
                             info: dict) -> None:
    """Add mm sizing, white background and Inkscape layers to a MuPDF SVG export."""
    import xml.etree.ElementTree as ET
    NS = "http://www.w3.org/2000/svg"
    ET.register_namespace("", NS)
    ET.register_namespace("inkscape", "http://www.inkscape.org/namespaces/inkscape")
    root = ET.fromstring(svg_raw)
    root.set("width", f"{w_mm:.3f}mm")
    root.set("height", f"{h_mm:.3f}mm")
    vb = root.get("viewBox")
    if not vb:
        root.set("viewBox", f"0 0 {w_mm:.3f} {h_mm:.3f}")
    # split children into vector vs text groups
    vec, txt = [], []
    for child in list(root):
        if child.tag.endswith("}text") or child.tag == "text":
            txt.append(child)
            root.remove(child)
        elif child.tag.endswith("}defs"):
            pass
    # everything remaining is vector
    for child in list(root):
        if child.tag.endswith("}defs"):
            continue
        if child.tag.endswith("}g"):
            root.remove(child)
            vec.append(child)
    mk = "{http://www.inkscape.org/namespaces/inkscape}"
    g0 = ET.SubElement(root, f"{{{NS}}}g", {"id": "layer-00_background",
                                            f"{mk}groupmode": "layer",
                                            f"{mk}label": "00 Background (white)"})
    ET.SubElement(g0, f"{{{NS}}}rect", {"x": "0", "y": "0", "width": f"{w_mm:.3f}",
                                        "height": f"{h_mm:.3f}", "fill": "#ffffff"})
    g1 = ET.SubElement(root, f"{{{NS}}}g", {"id": "layer-01_extracted_vectors",
                                            f"{mk}groupmode": "layer",
                                            f"{mk}label": "01 Extracted vectors"})
    for el in vec:
        g1.append(el)
    g2 = ET.SubElement(root, f"{{{NS}}}g", {"id": "layer-02_extracted_text",
                                            f"{mk}groupmode": "layer",
                                            f"{mk}label": "02 Extracted text (editable)"})
    for el in txt:
        g2.append(el)
    g3 = ET.SubElement(root, f"{{{NS}}}g", {"id": "layer-03_edits",
                                            f"{mk}groupmode": "layer",
                                            f"{mk}label": "03 Edits / annotations"})
    # metadata
    meta = ET.SubElement(root, f"{{{NS}}}metadata", {"id": "labfig-extract"})
    meta.text = json.dumps({"kind": "pdf_figure_extract",
                            "source_pdf": os.path.basename(info["source_pdf"]),
                            "page": info["page"], "clip_pt": info["clip_pt"],
                            "text_spans": info["text_count"]}, ensure_ascii=False)
    tree = ET.ElementTree(root)
    tree.write(out_svg, encoding="utf-8", xml_declaration=True)


# --------------------------------------------------------------------------- #
# heuristic scaffold
# --------------------------------------------------------------------------- #

EQUIP_ZH = ["反应釜", "反应器", "烧瓶", "烧杯", "锥形瓶", "试管", "离心管", "储液瓶", "储罐",
            "恒温槽", "水浴", "油浴", "加热套", "冷凝管", "冷凝器", "回流", "泵", "蠕动泵",
            "注射泵", "流量计", "压力表", "温度计", "热电偶", "传感器", "阀门", "三通阀",
            "色谱柱", "层析柱", "过滤器", "膜组件", "离心机", "搅拌器", "磁力搅拌", "干燥器",
            "真空泵", "收集瓶", "废液瓶", "缓冲瓶", "管路", "气瓶", "质量流量控制器",
            "pH计", "电极", "恒流泵", "进样器", "取样口", "控温模块", "电源", "紫外灯"]
EQUIP_EN = ["reactor", "flask", "beaker", "vessel", "tank", "reservoir", "pump",
            "valve", "sensor", "thermocouple", "thermometer", "column", "filter",
            "membrane", "centrifuge", "stirrer", "condenser", "collector", "reservoir",
            "flow meter", "mass flow controller", "syringe", "probe", "electrode",
            "power supply", "bath", "manifold", "sample loop", "injector"]
STEP_RE = re.compile(r"^\s*(?:\(?(\d{1,2})[\).、．:：]|第\s*(\d{1,2})\s*步|step\s*(\d{1,2})\b)",
                     re.I)
STAGE_RE = re.compile(r"^\s*(?:#+\s*)?(?:阶段|phase|stage|step)\s*[一二三四五六七八九十\d]+", re.I)
SENT_SPLIT = re.compile(r"(?<=[。；;!?！？])\s*|(?<=\.)\s+(?=[A-Z(])")


def _lines_of(text: str) -> list:
    return [ln.strip() for ln in (text or "").splitlines()]


def scaffold(material_texts: dict, case: dict = None, data_files: list | None = None) -> dict:
    """material_texts: {name: text}.  Returns a draft IR that MUST be reviewed."""
    entities, steps, stages, conns = [], [], [], []
    seen = {}
    for name, text in material_texts.items():
        for ln in _lines_of(text):
            if not ln or len(ln) > 400:
                continue
            m = STEP_RE.match(ln)
            if m:
                num = int(next(g for g in m.groups() if g))
                body = STEP_RE.sub("", ln).strip(" ：:-")
                steps.append({"id": f"S{num}", "order": num, "text": body,
                              "source": {"file": name, "locator": "numbered line",
                                         "quote": ln[:300], "confidence": "high"}})
                continue
            if STAGE_RE.match(ln):
                stages.append({"id": f"T{len(stages)+1}", "order": len(stages) + 1,
                               "title": ln.lstrip("# ").strip(),
                               "source": {"file": name, "locator": "heading",
                                          "quote": ln[:300], "confidence": "medium"}})
                continue
            for kw in EQUIP_ZH + EQUIP_EN:
                if kw.lower() in ln.lower():
                    key = kw.lower()
                    if key not in seen:
                        seen[key] = True
                        entities.append({
                            "id": f"E{len(entities)+1:02d}", "label": kw,
                            "kind": _guess_kind(kw),
                            "source": {"file": name, "locator": "mention",
                                       "quote": ln[:300], "confidence": "unverified",
                                       "note": "heuristic mention; verify the exact label and role"}})
                    break
    if not steps:
        # fall back to sentences that look procedural
        for name, text in material_texts.items():
            sents = [s.strip() for s in SENT_SPLIT.split(text or "") if len(s.strip()) > 12]
            for s in sents[:40]:
                if re.search(r"(先|然后|随后|接着|之后|最后|first|then|next|finally|after)", s, re.I):
                    steps.append({"id": f"S{len(steps)+1}", "order": len(steps) + 1,
                                  "text": s[:240],
                                  "source": {"file": name, "locator": "sentence",
                                             "quote": s[:300], "confidence": "low"}})
    # crude connections from co-mention in one sentence
    ents = [e for e in entities]
    for name, text in material_texts.items():
        for sent in SENT_SPLIT.split(text or ""):
            hits = [e for e in ents if e["label"].lower() in sent.lower()]
            if len(hits) == 2 and re.search(r"(进入|流入|通入|泵入|连接|接入|导入|流入|→|->|into|to|connected)",
                                            sent, re.I):
                conns.append({"id": f"C{len(conns)+1:02d}", "from": hits[0]["id"],
                              "to": hits[1]["id"], "flow": "material",
                              "source": {"file": name, "locator": "sentence",
                                         "quote": sent.strip()[:300],
                                         "confidence": "unverified",
                                         "note": "co-mention heuristic; verify direction"}})
    charts = []
    for f in (data_files or []):
        charts.append({"id": f"CH{len(charts)+1}", "type": "bar", "data_file": os.path.basename(f),
                       "x_title": "TODO", "y_title": "TODO",
                       "source": {"file": os.path.basename(f), "locator": "table",
                                  "confidence": "unverified"}})
    return {
        "ir_version": "1.0",
        "case_id": (case or {}).get("case_id") or (case or {}).get("id") or "case",
        "figure": {"kind": "graph" if entities else ("technical_route" if stages else "chart"),
                   "title": "TODO: figure title (from the case task)",
                   "canvas": {"width_mm": 180, "height_mm": 130, "dpi": 300},
                   "source_note": "TODO: cite the source files and page/line numbers"},
        "entities": entities,
        "connections": conns,
        "steps": steps,
        "stages": stages,
        "charts": charts,
        "_scaffold": {"review_required": True,
                      "note": "Heuristic draft only. Every label, connection direction and "
                              "numbering must be verified against the quoted source before use.",
                      "counts": {"entities": len(entities), "connections": len(conns),
                                 "steps": len(steps), "stages": len(stages), "charts": len(charts)}},
    }


def _guess_kind(word: str) -> str:
    w = word.lower()
    if any(k in w for k in ("泵", "pump")):
        return "pump"
    if any(k in w for k in ("阀", "valve")):
        return "valve"
    if any(k in w for k in ("传感器", "sensor", "电极", "electrode", "热电偶", "温度计",
                            "thermometer", "ph计", "流量计", "flow meter")):
        return "sensor"
    if any(k in w for k in ("柱", "column")):
        return "column"
    if any(k in w for k in ("瓶", "罐", "flask", "bottle", "tank", "reservoir", "储液")):
        return "vessel"
    if any(k in w for k in ("浴", "bath", "加热", "heater", "冷凝", "condenser")):
        return "heater"
    return "process"
