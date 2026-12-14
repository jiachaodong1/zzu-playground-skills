"""layout.py - IR -> geometry -> SVG for apparatus / process / technical-route figures.

The IR (intermediate representation) is the single source of truth: entities,
connections, steps, stages, legend, provenance.  Layout is deterministic: identical
IR always yields byte-identical SVG.
"""
from __future__ import annotations

import math
import re

from svgkit import (MM_PER_PT, SVG, attr, baseline_offset, contrast_text, darken,
                    esc, fmt_tick, lighten, measure, mix, nice_ticks, text_width,
                    vmetrics, wrap)

# --------------------------------------------------------------------------- #
# style tables
# --------------------------------------------------------------------------- #

KIND_STYLES = {
    "vessel":     {"fill": "#e8f1fa", "stroke": "#2c5f8a", "shape": "cylinder"},
    "tank":       {"fill": "#e8f1fa", "stroke": "#2c5f8a", "shape": "cylinder"},
    "reservoir":  {"fill": "#e8f1fa", "stroke": "#2c5f8a", "shape": "cylinder"},
    "reactor":    {"fill": "#dfeaf6", "stroke": "#1f4e79", "shape": "round"},
    "pump":       {"fill": "#e9f6ec", "stroke": "#2e7d32", "shape": "round"},
    "valve":      {"fill": "#fff4e0", "stroke": "#9a6b00", "shape": "round"},
    "sensor":     {"fill": "#f3e9fa", "stroke": "#6a3d9a", "shape": "round"},
    "instrument": {"fill": "#f3e9fa", "stroke": "#6a3d9a", "shape": "round"},
    "column":     {"fill": "#e6f4f1", "stroke": "#00695c", "shape": "round"},
    "heater":     {"fill": "#fdecea", "stroke": "#b71c1c", "shape": "round"},
    "cooler":     {"fill": "#e3f2fd", "stroke": "#0d47a1", "shape": "round"},
    "mixer":      {"fill": "#fff8e1", "stroke": "#8d6e00", "shape": "round"},
    "collector":  {"fill": "#eef2f7", "stroke": "#455a64", "shape": "cylinder"},
    "waste":      {"fill": "#f2f2f2", "stroke": "#616161", "shape": "round"},
    "process":    {"fill": "#eef4fb", "stroke": "#2c5f8a", "shape": "round"},
    "decision":   {"fill": "#fff6e0", "stroke": "#8a6d3b", "shape": "diamond"},
    "terminal":   {"fill": "#e8f5e9", "stroke": "#2e7d32", "shape": "stadium"},
    "stage":      {"fill": "#eef4fb", "stroke": "#2c5f8a", "shape": "round"},
    "deliverable":{"fill": "#fff9e6", "stroke": "#a67c00", "shape": "note"},
    "note":       {"fill": "#fffbe6", "stroke": "#b59a00", "shape": "note"},
    "group":      {"fill": "#f7f9fc", "stroke": "#9fb3c8", "shape": "round"},
    "default":    {"fill": "#eef2f7", "stroke": "#3b556e", "shape": "round"},
}

FLOW_STYLES = {
    "material":  {"color": "#1f6fb2", "dash": None,      "label_zh": "物料流", "label_en": "Material flow"},
    "liquid":    {"color": "#1f6fb2", "dash": None,      "label_zh": "液体流", "label_en": "Liquid flow"},
    "solution":  {"color": "#1f6fb2", "dash": None,      "label_zh": "溶液流", "label_en": "Solution flow"},
    "gas":       {"color": "#0f9bb0", "dash": "2.2,1.1", "label_zh": "气体流", "label_en": "Gas flow"},
    "coolant":   {"color": "#0f9bb0", "dash": "2.2,1.1", "label_zh": "冷却液", "label_en": "Coolant"},
    "energy":    {"color": "#c62828", "dash": "1.6,0.9", "label_zh": "能量/热", "label_en": "Energy/heat"},
    "heat":      {"color": "#c62828", "dash": "1.6,0.9", "label_zh": "热量",   "label_en": "Heat"},
    "signal":    {"color": "#2e7d32", "dash": "0.9,0.7", "label_zh": "信号",   "label_en": "Signal"},
    "data":      {"color": "#2e7d32", "dash": "0.9,0.7", "label_zh": "数据",   "label_en": "Data"},
    "electrical":{"color": "#6a3d9a", "dash": "2.6,1.0", "label_zh": "电气",   "label_en": "Electrical"},
    "waste":     {"color": "#616161", "dash": "1.0,1.0", "label_zh": "废料/废气", "label_en": "Waste"},
    "info":      {"color": "#2e7d32", "dash": "0.9,0.7", "label_zh": "信息",   "label_en": "Information"},
}
DEFAULT_FLOW = {"color": "#1f6fb2", "dash": None, "label_zh": "连接", "label_en": "Connection"}

PAD = 2.3
LBL_PT = 7.0
SUB_PT = 6.1
LH = 1.30
MIN_W = 21.0
MAX_LABEL_W = 42.0
COL_GAP = 17.0
ROW_GAP = 8.5
STUB = 3.4
MARGIN = 10.0


def _f(x) -> str:
    return f"{float(x):.3f}".rstrip("0").rstrip(".")


# --------------------------------------------------------------------------- #
# entity sizing
# --------------------------------------------------------------------------- #

def entity_texts(e: dict):
    label = e.get("label") or e.get("name") or e.get("id") or ""
    details = []
    if e.get("sub"):
        details.append(str(e["sub"]))
    for d in (e.get("details") or []):
        details.append(str(d))
    params = e.get("params") or {}
    if isinstance(params, dict):
        for k, v in params.items():
            if v is None or v == "":
                continue
            details.append(f"{k}: {v}" if not str(v).startswith((":", "=")) else f"{k}{v}")
    return str(label), details


def entity_size(e: dict):
    """Return (w, h, label_lines, detail_lines, badge_w)."""
    label, details = entity_texts(e)
    badge = 0.0
    if e.get("step_no") not in (None, "") or e.get("badge") not in (None, ""):
        badge = 6.6
    size = e.get("size") or {}
    if size.get("w_mm") and size.get("h_mm"):
        w, h = float(size["w_mm"]), float(size["h_mm"])
        inner = w - 2 * PAD - badge
        lines = wrap(label or "", max(4.0, inner), LBL_PT)
        det = []
        for d in details:
            det.extend(wrap(d, max(4.0, inner), SUB_PT))
        return w, h, lines, det, badge
    natural = text_width(label, LBL_PT) + 2 * PAD + badge + 1.4
    w = max(MIN_W + badge, min(natural, MAX_LABEL_W + badge))
    inner = w - 2 * PAD - badge
    lines = wrap(label or "", inner, LBL_PT) if label else [""]
    if label:
        w = max(w, max(text_width(l, LBL_PT) for l in lines) + 2 * PAD + badge + 1.0)
    det = []
    for d in details:
        for ln in wrap(d, inner, SUB_PT):
            det.append(ln)
    h = 2 * PAD + len(lines) * LBL_PT * MM_PER_PT * LH + len(det) * SUB_PT * MM_PER_PT * LH
    h = max(h, 11.0)
    return w, h, lines, det, badge


# --------------------------------------------------------------------------- #
# boxes / ports / routing
# --------------------------------------------------------------------------- #

class Box:
    __slots__ = ("eid", "x", "y", "w", "h", "lines", "details", "badge", "entity")

    def __init__(self, eid, x, y, w, h, lines, details, badge, entity):
        self.eid, self.x, self.y, self.w, self.h = eid, x, y, w, h
        self.lines, self.details, self.badge, self.entity = lines, details, badge, entity

    @property
    def cx(self): return self.x + self.w / 2
    @property
    def cy(self): return self.y + self.h / 2
    @property
    def right(self): return self.x + self.w
    @property
    def bottom(self): return self.y + self.h

    def inflate(self, d):
        return (self.x - d, self.y - d, self.w + 2 * d, self.h + 2 * d)


def _seg_hits_rect(x1, y1, x2, y2, rx, ry, rw, rh, pad=0.0) -> bool:
    xmin, ymin, xmax, ymax = rx - pad, ry - pad, rx + rw + pad, ry + rh + pad
    dx, dy = x2 - x1, y2 - y1
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x1 - xmin), (dx, xmax - x1), (-dy, y1 - ymin), (dy, ymax - y1)):
        if abs(p) < 1e-12:
            if q < 0:
                return False
        else:
            t = q / p
            if p < 0:
                t0 = max(t0, t)
            else:
                t1 = min(t1, t)
            if t0 > t1:
                return False
    return True


def _simplify(pts):
    out = []
    for p in pts:
        if out and abs(out[-1][0] - p[0]) < 1e-6 and abs(out[-1][1] - p[1]) < 1e-6:
            continue
        if len(out) >= 2:
            a, b = out[-2], out[-1]
            if (abs(a[0] - b[0]) < 1e-6 and abs(b[0] - p[0]) < 1e-6) or \
               (abs(a[1] - b[1]) < 1e-6 and abs(b[1] - p[1]) < 1e-6):
                out[-1] = p
                continue
        out.append(p)
    return out


def _length(pts):
    return sum(math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
               for i in range(len(pts) - 1))


def _anchor(box: Box, side: str, t: float):
    t = min(0.94, max(0.06, t))
    if side == "left":
        return (box.x, box.y + t * box.h), (-1.0, 0.0)
    if side == "right":
        return (box.right, box.y + t * box.h), (1.0, 0.0)
    if side == "top":
        return (box.x + t * box.w, box.y), (0.0, -1.0)
    return (box.x + t * box.w, box.bottom), (0.0, 1.0)


def _route(pa, na, pb, nb, src: Box, dst: Box, obstacles, back_channels, is_back):
    """Choose an orthogonal polyline from source port to target port."""
    qa = (pa[0] + na[0] * STUB, pa[1] + na[1] * STUB)
    qb = (pb[0] + nb[0] * STUB, pb[1] + nb[1] * STUB)
    cands = []

    def add(pts):
        pts = _simplify(pts)
        hits = 0
        for i in range(len(pts) - 1):
            for ob in obstacles:
                if ob is src or ob is dst:
                    continue
                if _seg_hits_rect(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1],
                                  ob.x, ob.y, ob.w, ob.h, pad=0.35):
                    hits += 1
        bends = max(0, len(pts) - 2)
        score = hits * 1000.0 + _length(pts) * 0.06 + bends * 2.0
        cands.append((score, pts, hits))

    if is_back or abs(na[0]) > 0.5:
        # horizontal exits
        mids = [(qa[0] + qb[0]) / 2.0]
        for ch in back_channels:
            mids.append(ch)
        for mid in mids:
            add([pa, qa, (mid, qa[1]), (mid, qb[1]), qb, pb])
        add([pa, qa, (qb[0], qa[1]), qb, pb])
        add([pa, qa, (qa[0], qb[1]), qb, pb])
        add([pa, qa, ((qa[0] + qb[0]) / 2, qa[1]), ((qa[0] + qb[0]) / 2, qb[1]), qb, pb])
        if is_back:
            for ych in back_channels:
                add([pa, qa, (qa[0], ych), (qb[0], ych), qb, pb])
    if abs(na[1]) > 0.5:
        mids = [(qa[1] + qb[1]) / 2.0]
        for mid in mids:
            add([pa, qa, (qa[0], mid), (qb[0], mid), qb, pb])
        add([pa, qa, (qa[0], qb[1]), qb, pb])
        add([pa, qa, (qb[0], qa[1]), qb, pb])
    if not cands:
        add([pa, qa, (qb[0], qa[1]), qb, pb])
    cands.sort(key=lambda c: c[0])
    return cands[0][1], cands[0][2]


def _rounded_path(pts, r=1.4) -> str:
    if len(pts) < 2:
        return ""
    d = [f"M {_f(pts[0][0])} {_f(pts[0][1])}"]
    for i in range(1, len(pts) - 1):
        p0, p1, p2 = pts[i - 1], pts[i], pts[i + 1]
        d1 = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
        d2 = math.hypot(p2[0] - p1[0], p2[1] - p1[1])
        if d1 < 1e-6 or d2 < 1e-6:
            continue
        rr = min(r, d1 / 2, d2 / 2)
        u1 = ((p0[0] - p1[0]) / d1, (p0[1] - p1[1]) / d1)
        u2 = ((p2[0] - p1[0]) / d2, (p2[1] - p1[1]) / d2)
        a = (p1[0] + u1[0] * rr, p1[1] + u1[1] * rr)
        b = (p1[0] + u2[0] * rr, p1[1] + u2[1] * rr)
        d.append(f"L {_f(a[0])} {_f(a[1])}")
        d.append(f"Q {_f(p1[0])} {_f(p1[1])} {_f(b[0])} {_f(b[1])}")
    d.append(f"L {_f(pts[-1][0])} {_f(pts[-1][1])}")
    return " ".join(d)


def _midpoint_on_longest(pts):
    best, seg = -1, 0
    for i in range(len(pts) - 1):
        l = math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
        if l > best:
            best, seg = l, i
    a, b = pts[seg], pts[seg + 1]
    return (a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (abs(b[0] - a[0]) >= abs(b[1] - a[1]))


# --------------------------------------------------------------------------- #
# graph layout
# --------------------------------------------------------------------------- #

def _compute_levels(entities, connections):
    ids = [e["id"] for e in entities]
    idset = set(ids)
    adj = {i: [] for i in ids}
    for c in connections:
        if c.get("from") in idset and c.get("to") in idset:
            adj[c["from"]].append((c["to"], c.get("id")))
    state, back = {}, set()

    def dfs(u):
        state[u] = 1
        for v, cid in adj[u]:
            if state.get(v) == 1:
                back.add(cid)
            elif not state.get(v):
                dfs(v)
        state[u] = 2

    for i in ids:
        if not state.get(i):
            dfs(i)
    level = {i: 0 for i in ids}
    for _ in range(len(ids) + 2):
        changed = False
        for c in connections:
            a, b = c.get("from"), c.get("to")
            if a in idset and b in idset and c.get("id") not in back:
                if level[b] < level[a] + 1:
                    level[b] = level[a] + 1
                    changed = True
        if not changed:
            break
    for e in entities:
        if e.get("level") is not None:
            try:
                level[e["id"]] = int(e["level"])
            except Exception:
                pass
    return level, back


def graph_layout(entities, connections):
    """Return (boxes, levels, back_edges, bbox) with boxes positioned."""
    level, back = _compute_levels(entities, connections)
    sized = {}
    for e in entities:
        sized[e["id"]] = entity_size(e)
    order = {e["id"]: (e.get("order") if e.get("order") is not None else i)
             for i, e in enumerate(entities)}
    # rows
    used, row = set(), {}
    for e in sorted(entities, key=lambda x: (level[x["id"]], order[x["id"]])):
        r = e.get("row")
        if r is None:
            r = 0
            while (level[e["id"]], r) in used:
                r += 1
        else:
            r = int(r)
        used.add((level[e["id"]], r))
        row[e["id"]] = r
    cols = sorted(set(level.values()))
    col_w = {}
    for c in cols:
        col_w[c] = max([sized[e["id"]][0] for e in entities if level[e["id"]] == c] or [MIN_W])
    rows = sorted(set(row.values()))
    row_h = {}
    for r in rows:
        row_h[r] = max([sized[e["id"]][1] for e in entities if row[e["id"]] == r] or [11.0])
    col_x, x = {}, 0.0
    for c in cols:
        col_x[c] = x
        x += col_w[c] + COL_GAP
    total_w = x - COL_GAP
    row_y, y = {}, 0.0
    for r in rows:
        row_y[r] = y
        y += row_h[r] + ROW_GAP
    total_h = y - ROW_GAP
    boxes = {}
    for e in entities:
        w, h, lines, det, badge = sized[e["id"]]
        c, r = level[e["id"]], row[e["id"]]
        bx = col_x[c] + (col_w[c] - w) / 2.0
        by = row_y[r] + (row_h[r] - h) / 2.0
        boxes[e["id"]] = Box(e["id"], bx, by, w, h, lines, det, badge, e)
    return boxes, level, back, (total_w, total_h)


# --------------------------------------------------------------------------- #
# main figure renderer
# --------------------------------------------------------------------------- #

class FigureResult:
    def __init__(self):
        self.geometry = {"boxes": {}, "edges": [], "texts": [], "legend": [],
                         "canvas": {}, "issues": []}
        self.issues = []

    def issue(self, code, msg, severity="warning", element=None):
        self.issues.append({"code": code, "message": msg, "severity": severity,
                            "element": element})
        self.geometry["issues"].append(self.issues[-1])


def _source_desc(e: dict) -> str:
    src = e.get("source") or {}
    if not src:
        return ""
    bits = []
    if src.get("file"):
        bits.append(str(src["file"]))
    if src.get("locator"):
        bits.append(str(src["locator"]))
    if src.get("quote"):
        bits.append('"%s"' % str(src["quote"])[:220])
    if src.get("confidence"):
        bits.append("confidence=%s" % src["confidence"])
    return " | ".join(bits)


def _kind_style(e: dict) -> dict:
    st = dict(KIND_STYLES.get(str(e.get("kind", "default")), KIND_STYLES["default"]))
    st.update({k: v for k, v in (e.get("style") or {}).items() if v})
    return st


def _draw_entity(svg: SVG, b: Box, res: FigureResult, show_step=True):
    e = b.entity
    st = _kind_style(e)
    fill, stroke = st["fill"], st["stroke"]
    shape = st.get("shape", "round")
    gid = f"ent-{b.eid}"
    svg.group(gid, label=f"{b.eid} {e.get('label', '')}",
              title=f"{e.get('label', '')} [{b.eid}]",
              desc=_source_desc(e) or "no source recorded",
              extra=f'data-entity="{attr(b.eid)}" data-kind="{attr(e.get("kind", ""))}"')
    if shape == "cylinder":
        svg.cylinder(b.x, b.y, b.w, b.h, fill=fill, stroke=stroke)
    elif shape == "diamond":
        svg.diamond(b.cx, b.cy, b.w, b.h, fill=fill, stroke=stroke)
    elif shape == "stadium":
        svg.rect(b.x, b.y, b.w, b.h, fill=fill, stroke=stroke, rx=b.h / 2)
    elif shape == "note":
        svg.rect(b.x, b.y, b.w, b.h, fill=fill, stroke=stroke, rx=1.2, dash="1.6,1.0")
    else:
        svg.rect(b.x, b.y, b.w, b.h, fill=fill, stroke=stroke, rx=1.8)
    if e.get("highlight"):
        svg.rect(b.x - 0.8, b.y - 0.8, b.w + 1.6, b.h + 1.6, fill="none",
                 stroke=str(e["highlight"]), sw=0.9, rx=2.4)
    tx = b.x + PAD + b.badge
    if b.badge:
        svg.rect(b.x + 0.35, b.y + 0.35, b.badge - 0.7, b.h - 0.7, fill=darken(stroke, 0.05),
                 stroke="none", rx=1.4)
        num = e.get("step_no") if e.get("step_no") not in (None, "") else e.get("badge")
        svg.text(b.x + 0.35 + (b.badge - 0.7) / 2, b.cy, str(num), size_pt=7.2,
                 anchor="middle", fill="#ffffff", weight="bold")
    top = b.y + PAD
    y = svg.text_block(tx, top, b.lines, size_pt=LBL_PT, fill="#101820",
                       weight="bold" if not e.get("plain") else "normal")
    if b.details:
        svg.text_block(tx, y + 0.25, b.details, size_pt=SUB_PT, fill="#4a5560")
    svg.end()
    res.geometry["boxes"][b.eid] = {"x": b.x, "y": b.y, "w": b.w, "h": b.h,
                                    "label": e.get("label", ""),
                                    "kind": e.get("kind", ""),
                                    "source": e.get("source") or {}}


def _flow_style(flow: str) -> dict:
    return FLOW_STYLES.get(str(flow or "material").lower(), DEFAULT_FLOW)


def _draw_connections(svg: SVG, ir: dict, boxes: dict, level: dict, back: set,
                      res: FigureResult, bottom_y: float):
    conns = [c for c in (ir.get("connections") or []) if c.get("from") in boxes and c.get("to") in boxes]
    # ports: gather by (entity, side)
    port_of = {}
    sides = {}
    for c in conns:
        a, b = boxes[c["from"]], boxes[c["to"]]
        if c["from"] == c["to"]:
            port_of[c["id"]] = ("top", "top")
            sides.setdefault((c["from"], "top"), []).append(c["id"])
            continue
        fs, ts = c.get("from_port"), c.get("to_port")
        if fs not in ("left", "right", "top", "bottom"):
            fs = ts = None
        if not fs:
            dx, dy = b.cx - a.cx, b.cy - a.cy
            if abs(dx) >= abs(dy) * 0.75:
                fs = "right" if dx >= 0 else "left"
                ts = "left" if dx >= 0 else "right"
            else:
                fs = "bottom" if dy >= 0 else "top"
                ts = "top" if dy >= 0 else "bottom"
        port_of[c["id"]] = (fs, ts)
        sides.setdefault((c["from"], fs), []).append(c["id"])
        sides.setdefault((c["to"], ts), []).append(c["id"])
    t_of = {}
    for (eid, side), cids in sides.items():
        box = boxes[eid]
        if side in ("left", "right"):
            cids.sort(key=lambda cid: boxes[conns[[x["id"] for x in conns].index(cid)]["to"]].cy
                      if conns[[x["id"] for x in conns].index(cid)]["from"] == eid
                      else boxes[conns[[x["id"] for x in conns].index(cid)]["from"]].cy)
        else:
            cids.sort(key=lambda cid: boxes[conns[[x["id"] for x in conns].index(cid)]["to"]].cx
                      if conns[[x["id"] for x in conns].index(cid)]["from"] == eid
                      else boxes[conns[[x["id"] for x in conns].index(cid)]["from"]].cx)
        n = len(cids)
        for i, cid in enumerate(cids):
            t_of[(eid, cid)] = (i + 1) / (n + 1)

    all_boxes = list(boxes.values())
    back_edges = [c for c in conns if boxes[c["to"]].cx <= boxes[c["from"]].cx and c["from"] != c["to"]]
    channel_y_base = max((b.bottom for b in all_boxes), default=bottom_y) + 5.0
    back_channels = [channel_y_base + 4.2 * k for k in range(max(1, len(back_edges)) + 1)]

    for c in conns:
        cid = c.get("id") or f"C{len(res.geometry['edges'])+1}"
        flow = _flow_style(c.get("flow"))
        color = c.get("color") or flow["color"]
        dash = (c.get("style") or {}).get("dash", flow["dash"]) if isinstance(c.get("style"), dict) else flow["dash"]
        width = float((c.get("style") or {}).get("width", 0.55)) if isinstance(c.get("style"), dict) else 0.55
        a, b = boxes[c["from"]], boxes[c["to"]]
        bidir = str(c.get("direction", "forward")).lower() in ("both", "bidirectional", "two-way")
        mk = svg.marker(color, 2.9)
        label = c.get("label") or ""
        svg.group(f"conn-{cid}", label=f"{cid} {label}".strip(),
                  title=f"{cid}: {c.get('from')} -> {c.get('to')}",
                  desc=_source_desc(c) or "connection without source record",
                  extra=f'data-conn="{attr(cid)}"')
        if c["from"] == c["to"]:
            bx = a
            x1, x2 = bx.cx - 5.0, bx.cx + 5.0
            top = bx.y - 7.0
            d = (f"M {_f(x1)} {_f(bx.y)} C {_f(x1)} {_f(top)} {_f(x2)} {_f(top)} "
                 f"{_f(x2)} {_f(bx.y)}")
            svg.path(d, stroke=color, sw=width, dash=dash, marker_end=mk)
            if label:
                svg.text((x1 + x2) / 2, top - 1.0, label, size_pt=5.8, anchor="middle",
                         fill=color, halo=True)
            res.geometry["edges"].append({"id": cid, "from": c["from"], "to": c["to"],
                                          "flow": c.get("flow"), "self_loop": True,
                                          "label": label})
            svg.end()
            continue
        fs, ts = port_of[cid]
        pa, na = _anchor(a, fs, t_of[(c["from"], cid)])
        pb, nb = _anchor(b, ts, t_of[(c["to"], cid)])
        is_back = cid in back or boxes[b.eid].cx <= boxes[a.eid].cx
        pts, hits = _route(pa, na, pb, nb, a, b, all_boxes, back_channels, is_back)
        svg.path(_rounded_path(pts), stroke=color, sw=width, dash=dash,
                 marker_end=mk, marker_start=mk if bidir else None)
        if label:
            mx, my, horiz = _midpoint_on_longest(pts)
            off = 2.3
            lx, ly = (mx, my - off) if horiz else (mx + off, my)
            svg.text(lx, ly, label, size_pt=5.8, anchor="middle", fill=color,
                     halo=True, rotate=None if horiz else -90)
        res.geometry["edges"].append({
            "id": cid, "from": c["from"], "to": c["to"], "flow": c.get("flow"),
            "label": label, "points": [[round(x, 2), round(y, 2)] for x, y in pts],
            "bidirectional": bidir, "back_edge": bool(is_back), "obstacle_hits": hits,
            "direction": c.get("direction", "forward"),
            "source": c.get("source") or {},
        })
        if hits:
            res.issue("EDGE_THROUGH_BOX",
                      f"connection {cid} crosses {hits} box(es) even after routing",
                      "warning", cid)
        svg.end()
    return conns


def _legend_items(ir: dict, conns: list):
    if ir.get("legend"):
        out = []
        for item in ir["legend"]:
            it = dict(item)
            if not it.get("color"):
                it["color"] = _flow_style(it.get("key", "")).get("color", DEFAULT_FLOW["color"])
            out.append(it)
        return out
    seen, out = set(), []
    for c in conns:
        f = str(c.get("flow", "material")).lower()
        if f in seen:
            continue
        seen.add(f)
        st = _flow_style(f)
        out.append({"key": f, "label": c.get("flow_label") or st["label_zh"],
                    "label_en": st["label_en"], "color": c.get("color") or st["color"],
                    "dash": st["dash"]})
    for k, st in KIND_STYLES.items():
        pass
    return out


def _draw_legend(svg: SVG, items, x, y, max_w, res: FigureResult, lang="zh"):
    if not items:
        return 0.0
    svg.layer("06_legend", "06 Legend")
    svg.group("legend", label="Legend", title="Legend",
              extra='data-role="legend"')
    size = 6.2
    row_h = 6.4
    cx, cy = x, y + row_h / 2
    maxx = x
    for it in items:
        label = it.get("label") or it.get("label_en") or it.get("key", "")
        if lang.startswith("en") and it.get("label_en"):
            label = it["label_en"]
        w_label = text_width(label, size)
        w_item = 8.6 + w_label + 4.5
        if cx + w_item > x + max_w and cx > x:
            cx = x
            cy += row_h
        color = it.get("color") or DEFAULT_FLOW["color"]
        dash = it.get("dash")
        mk = svg.marker(color, 2.4)
        svg.line(cx, cy, cx + 6.2, cy, stroke=color, sw=0.55, dash=dash)
        svg.path(f"M {_f(cx+6.2)} {_f(cy)} L {_f(cx+8.2)} {_f(cy)}", stroke=color,
                 sw=0.55, dash=dash, marker_end=mk)
        svg.text(cx + 9.2, cy, label, size_pt=size, fill="#26323d")
        res.geometry["legend"].append({"key": it.get("key"), "label": label,
                                       "color": color, "dash": dash})
        cx += w_item
        maxx = max(maxx, cx)
    svg.end()
    return cy + row_h / 2 - y


def _draw_title(svg: SVG, ir: dict, w: float, x: float, y: float, max_w: float,
                res: FigureResult):
    fig = ir.get("figure") or {}
    title = fig.get("title") or ir.get("title") or ""
    subtitle = fig.get("subtitle") or ""
    num = fig.get("number")
    if num and title:
        title = f"图 {num}  {title}" if not str(title).startswith("图") else title
    svg.layer("07_title", "07 Title")
    svg.group("title-block", label="Title", title=title or None)
    h = 0.0
    if title:
        size = float(fig.get("title_pt", 10.0))
        lines = wrap(title, max_w, size)
        for i, ln in enumerate(lines):
            svg.text(x, y + i * size * MM_PER_PT * 1.25, ln, size_pt=size,
                     fill="#0d1b2a", weight="bold", role="figure-title")
        h += len(lines) * size * MM_PER_PT * 1.25
        res.geometry["texts"].append({"role": "title", "text": title})
    if subtitle:
        size = float(fig.get("subtitle_pt", 7.4))
        y2 = y + h + 0.6
        lines = wrap(subtitle, max_w, size)
        for i, ln in enumerate(lines):
            svg.text(x, y2 + i * size * MM_PER_PT * 1.2, ln, size_pt=size,
                     fill="#4a5560", role="subtitle")
        h += 0.6 + len(lines) * size * MM_PER_PT * 1.2
    if title or subtitle:
        svg.line(x, y + h + 1.6, x + min(max_w, max(30.0, text_width(title, 10) if title else 30)),
                 y + h + 1.6, stroke="#9fb3c8", sw=0.35)
        h += 2.2
    svg.end()
    return h


def _draw_source_note(svg: SVG, ir: dict, x, y, max_w, res: FigureResult):
    fig = ir.get("figure") or {}
    note = fig.get("source_note")
    files = []
    for key in ("entities", "connections", "steps", "stages"):
        for item in (ir.get(key) or []):
            f = (item.get("source") or {}).get("file")
            if f and f not in files:
                files.append(f)
    if not note and files:
        note = "来源 / Sources: " + "；".join(files)
    if not note:
        return 0.0
    svg.layer("08_notes", "08 Notes")
    svg.group("source-note", label="Source note", title="Source note")
    size = 5.5
    lines = wrap(note, max_w, size)
    for i, ln in enumerate(lines):
        svg.text(x, y + i * size * MM_PER_PT * 1.28, ln, size_pt=size, fill="#5b6770",
                 role="source-note")
    svg.end()
    return len(lines) * size * MM_PER_PT * 1.28


def _draw_annotations(svg: SVG, ir: dict, boxes, res: FigureResult):
    anns = ir.get("annotations") or []
    if not anns:
        return
    svg.layer("05_labels", "05 Labels and annotations")
    for i, a in enumerate(anns):
        text = a.get("text") or ""
        if not text:
            continue
        at = a.get("at") or {}
        x, y = float(at.get("x_mm", 0)), float(at.get("y_mm", 0))
        size = float(a.get("size_pt", 6.2))
        anchor = a.get("anchor", "start")
        color = a.get("color", "#7a4a00")
        svg.group(f"ann-{a.get('id', i+1)}", label=f"Annotation {a.get('id', i+1)}",
                  title=text, desc=_source_desc(a))
        if a.get("box") is not None:
            b = a["box"]
            svg.rect(float(b.get("x", x - 1)), float(b.get("y", y - 6)),
                     float(b.get("w", text_width(text, size) + 2)),
                     float(b.get("h", size * MM_PER_PT * 1.5)),
                     fill=a.get("fill", "#fffdf2"), stroke=a.get("stroke", "#d9b44a"),
                     sw=0.35, rx=1.0)
        svg.text(x, y, text, size_pt=size, anchor=anchor, fill=color,
                 weight=a.get("weight", "normal"))
        target = a.get("arrow_to")
        if target and target in boxes:
            tb = boxes[target]
            tgt = a.get("arrow_point") or (tb.cx, tb.y)
            sx, sy = float(at.get("x_mm", x)), float(at.get("y_mm", y)) - 0.8
            svg.line(sx, sy, tgt[0], tgt[1], stroke=color, sw=0.4,
                     dash=a.get("dash", "1.2,0.8"))
        svg.end()


def _finish_canvas(svg_w: float, svg_h: float, fig: dict, res: FigureResult):
    canvas = fig.get("canvas") or {}
    want_w = canvas.get("width_mm")
    want_h = canvas.get("height_mm")
    w = float(want_w) if want_w else max(100.0, svg_w)
    h = float(want_h) if want_h else max(60.0, svg_h)
    if svg_w > w + 0.01 or svg_h > h + 0.01:
        res.issue("CANVAS_EXPANDED",
                  "content (%.1f x %.1f mm) exceeded requested canvas (%.1f x %.1f mm); canvas expanded"
                  % (svg_w, svg_h, w, h), "info")
        w = max(w, svg_w + 0.5)
        h = max(h, svg_h + 0.5)
    return w, h


# --------------------------------------------------------------------------- #
# figure builders
# --------------------------------------------------------------------------- #

def build_graph_figure(ir: dict) -> tuple:
    fig = ir.get("figure") or {}
    res = FigureResult()
    margin = float((fig.get("canvas") or {}).get("margin_mm", MARGIN))
    entities = ir.get("entities") or []
    if not entities:
        raise ValueError("IR has no entities")
    boxes, level, back, (dw, dh) = graph_layout(entities, ir.get("connections") or [])

    title = fig.get("title") or ""
    title_pt = float(fig.get("title_pt", 10.0))
    subtitle_pt = float(fig.get("subtitle_pt", 7.4))
    title_h = 0.0
    avail_w = max(70.0, float((fig.get("canvas") or {}).get("width_mm", 0)) - 2 * margin) \
        if (fig.get("canvas") or {}).get("width_mm") else max(80.0, dw)
    if title:
        title_h += len(wrap(title, avail_w, title_pt)) * title_pt * MM_PER_PT * 1.25
    if fig.get("subtitle"):
        title_h += len(wrap(fig["subtitle"], avail_w, subtitle_pt)) * subtitle_pt * MM_PER_PT * 1.2 + 0.6
    if title or fig.get("subtitle"):
        title_h += 2.6

    diagram_x0 = margin
    diagram_y0 = margin + title_h
    for b in boxes.values():
        b.x += diagram_x0
        b.y += diagram_y0

    legend_items = _legend_items(ir, ir.get("connections") or [])
    legend_h = (len(legend_items) > 0) * 7.0
    # source note height
    note = fig.get("source_note")
    files = []
    for key in ("entities", "connections", "steps", "stages"):
        for item in (ir.get(key) or []):
            f = (item.get("source") or {}).get("file")
            if f and f not in files:
                files.append(f)
    if not note and files:
        note = "来源 / Sources: " + "；".join(files)
    note_h = 0.0
    if note:
        note_h = len(wrap(note, max(60.0, avail_w), 5.5)) * 5.5 * MM_PER_PT * 1.28 + 2.0

    svg_w = max(dw + 2 * margin, 100.0)
    svg_h = margin + title_h + dh + 4.0 + legend_h + note_h + margin
    W, H = _finish_canvas(svg_w, svg_h, fig, res)

    svg = SVG(W, H, title=fig.get("title", ""))
    svg.meta.update({"generator": "labfig", "ir_version": ir.get("ir_version", "1.0"),
                     "case_id": ir.get("case_id", ""), "figure_kind": "graph",
                     "entity_ids": [e.get("id") for e in entities],
                     "source_files": files})
    # background
    svg.rect(0, 0, W, H, fill=fig.get("background", "#ffffff"))
    # optional zones
    _draw_zones(svg, ir, boxes, res)
    th = _draw_title(svg, ir, W, margin, margin + 3.2, max(30.0, W - 2 * margin), res)
    svg.layer("02_connections", "02 Connections")
    conns = _draw_connections(svg, ir, boxes, level, back, res,
                              bottom_y=max((b.bottom for b in boxes.values()), default=0) + diagram_y0)
    svg.layer("03_entities", "03 Entities")
    for e in entities:
        _draw_entity(svg, boxes[e["id"]], res)
    _draw_annotations(svg, ir, boxes, res)
    y_after = diagram_y0 + dh + 4.0
    lh = _draw_legend(svg, legend_items, margin, y_after, max(40.0, W - 2 * margin), res,
                      lang=str(fig.get("language", "zh")))
    if note:
        _draw_source_note(svg, ir, margin, y_after + max(lh, 0) + (1.5 if legend_items else 0),
                          max(60.0, W - 2 * margin), res)
    res.geometry["canvas"] = {"width_mm": round(W, 2), "height_mm": round(H, 2),
                              "requested": {"width_mm": (fig.get("canvas") or {}).get("width_mm"),
                                            "height_mm": (fig.get("canvas") or {}).get("height_mm")}}
    return svg, res


def _draw_zones(svg: SVG, ir: dict, boxes, res: FigureResult):
    zones = ir.get("zones") or []
    if not zones:
        return
    svg.layer("01_panels", "01 Zones and panels")
    for i, z in enumerate(zones):
        if z.get("entities"):
            bs = [boxes[x] for x in z["entities"] if x in boxes]
            if not bs:
                continue
            x = min(b.x for b in bs) - 4.5
            y = min(b.y for b in bs) - 6.0
            w = max(b.right for b in bs) - x + 4.5
            h = max(b.bottom for b in bs) - y + 4.5
        else:
            x, y = float(z.get("x", 0)), float(z.get("y", 0))
            w, h = float(z.get("w", 10)), float(z.get("h", 10))
        color = z.get("color", "#7d9bb8")
        svg.group(f"zone-{z.get('id', i+1)}", label=f"Zone {z.get('label', i+1)}",
                  title=z.get("label", ""), desc=_source_desc(z))
        svg.rect(x, y, w, h, fill=z.get("fill", "#f4f7fb"), stroke=color, sw=0.35,
                 rx=3.0, dash=z.get("dash", "2.4,1.4"), opacity=z.get("opacity"))
        if z.get("label"):
            svg.text(x + 2.4, y + 3.4, str(z["label"]), size_pt=6.0, fill=darken(color, 0.25),
                     weight="bold", halo=True)
        svg.end()


# --------------------------------------------------------------------------- #
# technical route
# --------------------------------------------------------------------------- #

ROUTE_ACCENTS = ["#1f6fb2", "#2e7d32", "#b8860b", "#c62828", "#6a3d9a", "#00695c"]


def build_route_figure(ir: dict) -> tuple:
    fig = ir.get("figure") or {}
    res = FigureResult()
    margin = float((fig.get("canvas") or {}).get("margin_mm", MARGIN))
    stages = list(ir.get("stages") or [])
    if not stages:
        raise ValueError("IR has no stages for a technical-route figure")
    stages.sort(key=lambda s: (s.get("order") if s.get("order") is not None else 0))
    n = len(stages)
    per_row = int(fig.get("stages_per_row", 4 if n > 4 else n))
    per_row = max(1, min(per_row, n))
    rows = [stages[i:i + per_row] for i in range(0, n, per_row)]
    gap = 9.0
    card_w_min = 34.0
    canvas_w = (fig.get("canvas") or {}).get("width_mm")
    content_w = (float(canvas_w) - 2 * margin) if canvas_w else max(n * (card_w_min + gap) - gap, 120.0)
    card_w = max(card_w_min, (content_w - gap * (per_row - 1)) / per_row)
    content_w = max(content_w, per_row * card_w + gap * (per_row - 1))

    body_pt = float(fig.get("stage_body_pt", 6.4))
    head_pt = float(fig.get("stage_title_pt", 7.6))
    label_pt = 5.9

    def section_lines(st):
        out = []
        for key, label in (("goal", "目标"), ("methods", "方法"), ("inputs", "输入"),
                           ("outputs", "输出"), ("deliverables", "交付物")):
            val = st.get(key)
            if not val:
                continue
            items = val if isinstance(val, list) else [val]
            lines = []
            for it in items:
                wrapped = wrap(str(it), card_w - 2 * PAD - 3.4, body_pt)
                if wrapped:
                    wrapped[0] = "• " + wrapped[0]
                    lines.extend(wrapped)
            out.append((label, lines))
        return out

    def card_height(st):
        h = PAD + head_pt * MM_PER_PT * 1.25 * max(1, len(wrap(st.get("title", ""), card_w - 13.5, head_pt)))
        h += 1.2
        for label, lines in section_lines(st):
            h += label_pt * MM_PER_PT * 1.2 + 0.3
            h += len(lines) * body_pt * MM_PER_PT * 1.28 + 1.0
        if st.get("milestone"):
            h += 6.4
        return h + PAD + 1.0

    heights = {}
    for st in stages:
        heights[id(st)] = card_height(st)
    row_h = []
    for r in rows:
        row_h.append(max(heights[id(s)] for s in r))

    title = fig.get("title") or ""
    title_h = 0.0
    if title:
        title_h = len(wrap(title, content_w, 10.0)) * 10.0 * MM_PER_PT * 1.25 + 1.6
    if fig.get("subtitle"):
        title_h += len(wrap(fig["subtitle"], content_w, 7.4)) * 7.4 * MM_PER_PT * 1.2 + 0.6
    if title or fig.get("subtitle"):
        title_h += 3.0

    svg_w = max(content_w + 2 * margin, 110.0)
    svg_h = margin + title_h + sum(row_h) + gap * (len(rows) - 1) + 8.0 + margin
    W, H = _finish_canvas(svg_w, svg_h, fig, res)

    svg = SVG(W, H, title=title)
    files = []
    for s in stages:
        f = (s.get("source") or {}).get("file")
        if f and f not in files:
            files.append(f)
    svg.meta.update({"generator": "labfig", "ir_version": ir.get("ir_version", "1.0"),
                     "case_id": ir.get("case_id", ""), "figure_kind": "technical_route",
                     "stage_ids": [s.get("id") for s in stages], "source_files": files})
    svg.rect(0, 0, W, H, fill=fig.get("background", "#ffffff"))
    _draw_title(svg, ir, W, margin, margin + 3.2, content_w, res)

    pos = {}
    y = margin + title_h
    for ri, r in enumerate(rows):
        x = margin
        for st in r:
            pos[st["id"]] = (x, y, card_w, row_h[ri])
            x += card_w + gap
        y += row_h[ri] + gap
    svg.layer("02_connections", "02 Stage flow")
    for ri, r in enumerate(rows):
        for a, b in zip(r, r[1:]):
            x1, y1, w1, h1 = pos[a["id"]]
            x2, _, _, _ = pos[b["id"]]
            ym = y1 + 4.0
            svg.line(x1 + w1 + 1.0, ym, x2 - 1.2, ym, stroke="#41576b", sw=0.9)
            mk = svg.marker("#41576b", 3.0)
            svg.path(f"M {_f(x1 + w1 + 0.2)} {_f(ym)} L {_f(x2 - 1.0)} {_f(ym)}",
                     stroke="#41576b", sw=0.9, marker_end=mk)
        if ri + 1 < len(rows):
            x1, y1, w1, h1 = pos[r[-1]["id"]]
            x2, y2, _, _ = pos[rows[ri + 1][0]["id"]]
            svg.path(f"M {_f(x1 + w1/2)} {_f(y1+h1+0.8)} L {_f(x1 + w1/2)} {_f(y1+h1+gap-1.2)} "
                     f"L {_f(x2 + w1/2)} {_f(y1+h1+gap-1.2)} L {_f(x2 + w1/2)} {_f(y2-1.0)}",
                     stroke="#41576b", sw=0.7, dash="1.6,1.0")

    # stage cards
    svg.layer("03_entities", "03 Stages")
    for si, st in enumerate(stages):
        x, y, w, h = pos[st["id"]]
        accent = st.get("color") or ROUTE_ACCENTS[si % len(ROUTE_ACCENTS)]
        fill = st.get("fill") or lighten(accent, 0.93)
        svg.group(f"stage-{st.get('id', si+1)}", label=f"{st.get('id', si+1)} {st.get('title','')}",
                  title=st.get("title", ""), desc=_source_desc(st),
                  extra=f'data-stage="{attr(st.get("id", ""))}"')
        svg.rect(x, y, w, h, fill=fill, stroke=accent, sw=0.5, rx=2.2)
        svg.rect(x, y, w, 8.6, fill=accent, stroke="none", rx=2.2)
        svg.rect(x, y + 5.2, w, 3.4, fill=accent, stroke="none")
        num = st.get("label") or f"阶段 {si+1}"
        svg.text(x + PAD, y + 6.0, str(num), size_pt=5.9, fill="#ffffff", weight="bold")
        head_lines = wrap(st.get("title", ""), w - 2 * PAD, head_pt)
        ty = y + 8.6 + 1.0
        svg.text_block(x + PAD, ty, head_lines, size_pt=head_pt, fill="#12242f", weight="bold")
        cy = ty + len(head_lines) * head_pt * MM_PER_PT * 1.25 + 1.2
        for label, lines in section_lines(st):
            svg.text(x + PAD, cy + label_pt * MM_PER_PT * 0.9, label, size_pt=label_pt,
                     fill=darken(accent, 0.15), weight="bold")
            cy += label_pt * MM_PER_PT * 1.2 + 0.3
            svg.text_block(x + PAD + 0.4, cy, lines, size_pt=body_pt, fill="#243440")
            cy += len(lines) * body_pt * MM_PER_PT * 1.28 + 1.0
        if st.get("milestone"):
            mw = w - 2 * PAD
            mh = 5.2
            my = y + h - PAD - mh
            svg.rect(x + PAD, my, mw, mh, fill="#ffffff", stroke=accent, sw=0.4, rx=2.4)
            svg.polygon([(x + PAD + 3.0, my + mh / 2 - 1.4), (x + PAD + 4.4, my + mh / 2),
                         (x + PAD + 3.0, my + mh / 2 + 1.4), (x + PAD + 1.6, my + mh / 2)],
                        fill=accent, stroke="none")
            svg.text(x + PAD + 5.6, my + mh / 2, "里程碑: " + str(st["milestone"]),
                     size_pt=5.6, fill=darken(accent, 0.1))
        svg.end()
        res.geometry["boxes"][st.get("id", f"S{si+1}")] = {
            "x": x, "y": y, "w": w, "h": h, "label": st.get("title", ""),
            "kind": "stage", "source": st.get("source") or {}}

    # dependency arcs (non-consecutive only)
    svg.layer("04_dependencies", "04 Dependencies")
    order_index = {s["id"]: i for i, s in enumerate(stages)}
    for st in stages:
        for dep in (st.get("depends_on") or []):
            if dep not in pos or st["id"] not in pos:
                continue
            if order_index.get(dep, -99) == order_index.get(st["id"], -98) - 1:
                continue
            x1, y1, w1, h1 = pos[dep]
            x2, y2, w2, h2 = pos[st["id"]]
            ytop = min(y1, y2) - 2.6
            svg.path(f"M {_f(x1 + w1/2)} {_f(y1)} C {_f(x1 + w1/2)} {_f(ytop-4)} "
                     f"{_f(x2 + w2/2)} {_f(ytop-4)} {_f(x2 + w2/2)} {_f(y2)}",
                     stroke="#8a6d3b", sw=0.45, dash="1.8,1.1",
                     marker_end=svg.marker("#8a6d3b", 2.6))
    svg.layer("05_labels", "05 Labels")
    res.geometry["canvas"] = {"width_mm": round(W, 2), "height_mm": round(H, 2),
                              "requested": {"width_mm": (fig.get("canvas") or {}).get("width_mm"),
                                            "height_mm": (fig.get("canvas") or {}).get("height_mm")}}
    return svg, res
