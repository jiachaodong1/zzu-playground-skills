"""Minimal, dependency-free PPTX writer (Office Open XML PresentationML).

Builds a valid .pptx with text boxes, bullets, rectangles, images, speaker
notes and a theme. It intentionally does not need python-pptx, so the skill
works in a bare evaluation image; when python-pptx is available, build_deck.py
prefers it for template inheritance.
"""
from __future__ import annotations

import struct
import zipfile
from xml.sax.saxutils import escape

EMU = 914400
NS_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
NS_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
NS_CT = "http://schemas.openxmlformats.org/package/2006/content-types"

DEFAULT_THEME = {
    "dk1": "000000", "lt1": "FFFFFF", "dk2": "1F3864", "lt2": "E7E6E6",
    "accent1": "2E75B6", "accent2": "ED7D31", "accent3": "A5A5A5",
    "accent4": "FFC000", "accent5": "5B9BD5", "accent6": "70AD47",
    "hlink": "0563C1", "folHlink": "954F72",
    "major": "Calibri Light", "minor": "Calibri",
}


def esc(s):
    return escape(str(s if s is not None else ""))


def emu(inches):
    return int(round(float(inches) * EMU))


def _image_size(path):
    """Return (width_px, height_px) for PNG/JPEG, else (None, None)."""
    try:
        with open(path, "rb") as f:
            head = f.read(32)
            if head[:8] == b"\x89PNG\r\n\x1a\n":
                w, h = struct.unpack(">II", head[16:24])
                return w, h
            if head[:2] == b"\xff\xd8":
                f.seek(2)
                while True:
                    b = f.read(1)
                    while b and b != b"\xff":
                        b = f.read(1)
                    if not b:
                        return None, None
                    marker = f.read(1)
                    while marker == b"\xff":
                        marker = f.read(1)
                    if not marker:
                        return None, None
                    m = marker[0]
                    if m in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                        length = struct.unpack(">H", f.read(2))[0]
                        data = f.read(length - 2)
                        h, w = struct.unpack(">HH", data[1:5])
                        return w, h
                    length = struct.unpack(">H", f.read(2))[0]
                    f.seek(length - 2, 1)
    except Exception:
        pass
    return None, None


def _fit(path, box_w, box_h):
    w, h = _image_size(path)
    if not w or not h:
        return box_w, box_h
    scale = min(box_w / w, box_h / h)
    return w * scale, h * scale


def _run(text, size=None, bold=False, color=None, font=None):
    rpr = ['<a:rPr lang="en-US"']
    if size:
        rpr.append(f' sz="{int(round(float(size) * 100))}"')
    if bold:
        rpr.append(' b="1"')
    rpr.append(">")
    if color:
        rpr.append(f'<a:solidFill><a:srgbClr val="{esc(color).lstrip("#")}"/></a:solidFill>')
    if font:
        rpr.append(f'<a:latin typeface="{esc(font)}"/><a:ea typeface="{esc(font)}"/>')
    rpr.append("</a:rPr>")
    return f"<a:r>{''.join(rpr)}<a:t>{esc(text)}</a:t></a:r>"


def _para(text="", size=18, bold=False, color="222222", font=None, align="l",
          bullet=False, level=0):
    ppr = [f'<a:pPr algn="{align}"']
    if level:
        ppr.append(f' lvl="{int(level)}"')
    ppr.append(">")
    if bullet:
        ppr.append(f'<a:buFont typeface="Arial"/><a:buChar char="•"/>')
    else:
        ppr.append("<a:buNone/>")
    ppr.append("</a:pPr>")
    runs = _run(text, size, bold, color, font) if text != "" else ""
    return f"<a:p>{''.join(ppr)}{runs}</a:p>"


def _text_shape(sid, name, x, y, w, h, paragraphs, anchor="t", fill=None,
                line=None, inset=0.05):
    fill_xml = (f'<a:solidFill><a:srgbClr val="{esc(fill).lstrip("#")}"/></a:solidFill>'
                if fill else "<a:noFill/>")
    line_xml = (f'<a:ln w="12700"><a:solidFill><a:srgbClr val="{esc(line).lstrip("#")}"/></a:solidFill></a:ln>'
                if line else "<a:ln><a:noFill/></a:ln>")
    return f'''<p:sp>
  <p:nvSpPr><p:cNvPr id="{sid}" name="{esc(name)}"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>
  <p:spPr><a:xfrm><a:off x="{emu(x)}" y="{emu(y)}"/><a:ext cx="{emu(w)}" cy="{emu(h)}"/></a:xfrm>
    <a:prstGeom prst="rect"><a:avLst/></a:prstGeom>{fill_xml}{line_xml}</p:spPr>
  <p:txBody><a:bodyPr wrap="square" anchor="{anchor}" lIns="{emu(inset)}" rIns="{emu(inset)}" tIns="{emu(inset)}" bIns="{emu(inset)}"/><a:lstStyle/>{''.join(paragraphs)}</p:txBody>
</p:sp>'''


def _rect_shape(sid, name, x, y, w, h, fill=None, line=None, radius=False):
    fill_xml = (f'<a:solidFill><a:srgbClr val="{esc(fill).lstrip("#")}"/></a:solidFill>'
                if fill else "<a:noFill/>")
    line_xml = (f'<a:ln w="12700"><a:solidFill><a:srgbClr val="{esc(line).lstrip("#")}"/></a:solidFill></a:ln>'
                if line else "<a:ln><a:noFill/></a:ln>")
    prst = "roundRect" if radius else "rect"
    return f'''<p:sp>
  <p:nvSpPr><p:cNvPr id="{sid}" name="{esc(name)}"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>
  <p:spPr><a:xfrm><a:off x="{emu(x)}" y="{emu(y)}"/><a:ext cx="{emu(w)}" cy="{emu(h)}"/></a:xfrm>
    <a:prstGeom prst="{prst}"><a:avLst/></a:prstGeom>{fill_xml}{line_xml}</p:spPr>
</p:sp>'''


def _pic_shape(sid, rid, name, x, y, w, h, descr=""):
    return f'''<p:pic>
  <p:nvPicPr><p:cNvPr id="{sid}" name="{esc(name)}" descr="{esc(descr)}"/><p:cNvPicPr><a:picLocks noChangeAspect="1"/></p:cNvPicPr><p:nvPr/></p:nvPicPr>
  <p:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></p:blipFill>
  <p:spPr><a:xfrm><a:off x="{emu(x)}" y="{emu(y)}"/><a:ext cx="{emu(w)}" cy="{emu(h)}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>
</p:pic>'''


def theme_xml(theme):
    t = dict(DEFAULT_THEME)
    t.update(theme or {})
    return f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<a:theme xmlns:a="{NS_A}" name="PlaygroundTheme">
<a:themeElements>
<a:clrScheme name="Playground"><a:dk1><a:srgbClr val="{t['dk1']}"/></a:dk1><a:lt1><a:srgbClr val="{t['lt1']}"/></a:lt1><a:dk2><a:srgbClr val="{t['dk2']}"/></a:dk2><a:lt2><a:srgbClr val="{t['lt2']}"/></a:lt2><a:accent1><a:srgbClr val="{t['accent1']}"/></a:accent1><a:accent2><a:srgbClr val="{t['accent2']}"/></a:accent2><a:accent3><a:srgbClr val="{t['accent3']}"/></a:accent3><a:accent4><a:srgbClr val="{t['accent4']}"/></a:accent4><a:accent5><a:srgbClr val="{t['accent5']}"/></a:accent5><a:accent6><a:srgbClr val="{t['accent6']}"/></a:accent6><a:hlink><a:srgbClr val="{t['hlink']}"/></a:hlink><a:folHlink><a:srgbClr val="{t['folHlink']}"/></a:folHlink></a:clrScheme>
<a:fontScheme name="Playground"><a:majorFont><a:latin typeface="{t['major']}"/><a:ea typeface=""/><a:cs typeface=""/></a:majorFont><a:minorFont><a:latin typeface="{t['minor']}"/><a:ea typeface=""/><a:cs typeface=""/></a:minorFont></a:fontScheme>
<a:fmtScheme name="Playground"><a:fillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:fillStyleLst><a:lnStyleLst><a:ln w="6350"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln><a:ln w="12700"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln><a:ln w="19050"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln></a:lnStyleLst><a:effectStyleLst><a:effectStyle><a:effectLst/></a:effectStyle><a:effectStyle><a:effectLst/></a:effectStyle><a:effectStyle><a:effectLst/></a:effectStyle></a:effectStyleLst><a:bgFillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:bgFillStyleLst></a:fmtScheme>
</a:themeElements>
</a:theme>'''


def master_xml():
    ph_title = '''<p:sp><p:nvSpPr><p:cNvPr id="1" name="Title Placeholder 1"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr><p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr><p:spPr><a:xfrm><a:off x="457200" y="274638"/><a:ext cx="11430000" cy="1143000"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr><p:txBody><a:bodyPr/><a:lstStyle/><a:p/></p:txBody></p:sp>'''
    ph_body = '''<p:sp><p:nvSpPr><p:cNvPr id="2" name="Body Placeholder 2"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr><p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr><p:spPr><a:xfrm><a:off x="685800" y="1600200"/><a:ext cx="10668000" cy="4525963"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr><p:txBody><a:bodyPr/><a:lstStyle/><a:p/></p:txBody></p:sp>'''
    return f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:sldMaster xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}">
<p:cSld><p:bg><p:bgPr><a:solidFill><a:schemeClr val="lt1"/></a:solidFill><a:effectLst/></p:bgPr></p:bg><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>{ph_title}{ph_body}</p:spTree></p:cSld>
<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>
<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst>
</p:sldMaster>'''


def layout_xml():
    return f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:sldLayout xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}" type="titleOnly" preserve="1">
<p:cSld name="Title Only"><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>
<p:sp><p:nvSpPr><p:cNvPr id="2" name="Title 1"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr><p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr><p:spPr><a:xfrm><a:off x="457200" y="274638"/><a:ext cx="11430000" cy="1143000"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr><p:txBody><a:bodyPr/><a:lstStyle/><a:p/></p:txBody></p:sp>
</p:spTree></p:cSld>
<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>
</p:sldLayout>'''


def notes_master_xml():
    ph = '''<p:sp><p:nvSpPr><p:cNvPr id="2" name="Notes Placeholder"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr><p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr><p:spPr><a:xfrm><a:off x="685800" y="4343400"/><a:ext cx="5486400" cy="4114800"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr><p:txBody><a:bodyPr/><a:lstStyle/><a:p/></p:txBody></p:sp>'''
    return f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:notesMaster xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}"><p:cSld><p:bg><p:bgRef idx="1001"><a:schemeClr val="bg1"/></p:bgRef></p:bg><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>{ph}</p:spTree></p:cSld><p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/><p:notesStyle><a:lvl1pPr marL="0" algn="l"><a:defRPr sz="1200"/></a:lvl1pPr></p:notesStyle></p:notesMaster>'''


def _rels(items):
    body = "".join(
        f'<Relationship Id="{rid}" Type="{typ}" Target="{target}"/>'
        for rid, typ, target in items)
    return f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="{NS_PKG}">{body}</Relationships>'


def write_pptx(path, slides, theme=None, slide_w=13.333, slide_h=7.5,
               title="", author="Playground skill"):
    """slides: list of {"shapes":[...], "notes":str, "background":hex|None, "name":str}"""
    theme = dict(DEFAULT_THEME, **(theme or {}))
    n = len(slides)
    files = {}
    notes_set = {i for i, sl in enumerate(slides, start=1) if sl.get("notes")}
    files["[Content_Types].xml"] = _content_types(n, notes_set)
    files["_rels/.rels"] = _rels([
        ("rId1", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument", "ppt/presentation.xml"),
        ("rId2", "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties", "docProps/core.xml"),
        ("rId3", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties", "docProps/app.xml"),
    ])
    files["docProps/core.xml"] = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>{esc(title)}</dc:title><dc:creator>{esc(author)}</dc:creator><cp:lastModifiedBy>{esc(author)}</cp:lastModifiedBy></cp:coreProperties>'''
    files["docProps/app.xml"] = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"><Application>Playground skill</Application></Properties>'''
    files["ppt/theme/theme1.xml"] = theme_xml(theme)
    files["ppt/slideMasters/slideMaster1.xml"] = master_xml()
    files["ppt/slideMasters/_rels/slideMaster1.xml.rels"] = _rels([
        ("rId1", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout", "../slideLayouts/slideLayout1.xml"),
        ("rId2", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme", "../theme/theme1.xml"),
    ])
    files["ppt/slideLayouts/slideLayout1.xml"] = layout_xml()
    files["ppt/slideLayouts/_rels/slideLayout1.xml.rels"] = _rels([
        ("rId1", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster", "../slideMasters/slideMaster1.xml"),
    ])
    files["ppt/notesMasters/notesMaster1.xml"] = notes_master_xml()
    files["ppt/notesMasters/_rels/notesMaster1.xml.rels"] = _rels([
        ("rId1", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme", "../theme/theme1.xml"),
    ])
    files["ppt/presProps.xml"] = f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<p:presentationPr xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}"/>'
    files["ppt/viewProps.xml"] = f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<p:viewPr xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}"/>'
    files["ppt/tableStyles.xml"] = f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<a:tblStyleLst xmlns:a="{NS_A}" def="{{5C22544A-7EE6-4342-B048-85BDC9FD1C3A}}"/>'

    sld_ids = []
    pres_rels = [("rId1", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster", "slideMasters/slideMaster1.xml")]
    media = {}
    for i, slide in enumerate(slides, start=1):
        sid = 256 + i - 1
        pr_id = f"rId{i + 1}"
        sld_ids.append((sid, pr_id))
        pres_rels.append((pr_id, "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide", f"slides/slide{i}.xml"))
        slide_rels = [
            ("rId1", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout", "../slideLayouts/slideLayout1.xml"),
        ]
        shapes_xml = []
        shape_id = 2
        img_idx = 0
        for sh in slide.get("shapes", []):
            kind = sh.get("kind", "text")
            if kind == "text":
                paras = []
                for p in sh.get("paragraphs", []):
                    paras.append(_para(p.get("text", ""), p.get("size"), p.get("bold", False),
                                       p.get("color", "222222"), p.get("font"),
                                       p.get("align", "l"), p.get("bullet", False),
                                       p.get("level", 0)))
                shapes_xml.append(_text_shape(shape_id, sh.get("name", f"Text {shape_id}"),
                                              sh["x"], sh["y"], sh["w"], sh["h"], paras,
                                              sh.get("anchor", "t"), sh.get("fill"), sh.get("line"),
                                              sh.get("inset", 0.05)))
                shape_id += 1
            elif kind == "rect":
                shapes_xml.append(_rect_shape(shape_id, sh.get("name", f"Rect {shape_id}"),
                                              sh["x"], sh["y"], sh["w"], sh["h"],
                                              sh.get("fill"), sh.get("line"), sh.get("radius", False)))
                shape_id += 1
            elif kind == "image":
                src = sh["path"]
                ext = src.rsplit(".", 1)[-1].lower()
                if ext == "jpg":
                    ext = "jpeg"
                img_idx += 1
                media_name = f"image{len(media) + 1}.{ext}"
                media[media_name] = src
                rid = f"rId{len(slide_rels) + 1}"
                slide_rels.append((rid, "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image", f"../media/{media_name}"))
                w = sh.get("w") or 6.0
                h = sh.get("h") or 4.0
                if sh.get("fit", True) and not (sh.get("exact_size")):
                    fw, fh = _fit(src, w, h)
                else:
                    fw, fh = w, h
                x = sh.get("x", 0) + (w - fw) / 2.0
                y = sh.get("y", 0) + (h - fh) / 2.0
                shapes_xml.append(_pic_shape(shape_id, rid, sh.get("name", f"Picture {img_idx}"),
                                             x, y, fw, fh, sh.get("caption", "")))
                shape_id += 1
        bg = ""
        if slide.get("background"):
            bg = f'<p:bg><p:bgPr><a:solidFill><a:srgbClr val="{esc(slide["background"]).lstrip("#")}"/></a:solidFill><a:effectLst/></p:bgPr></p:bg>'
        files[f"ppt/slides/slide{i}.xml"] = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:sld xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}"><p:cSld>{bg}<p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>{''.join(shapes_xml)}</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>'''
        notes = slide.get("notes") or ""
        if notes:
            nr_id = f"rId{len(slide_rels) + 1}"
            slide_rels.append((nr_id, "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide", f"../notesSlides/notesSlide{i}.xml"))
            files[f"ppt/notesSlides/notesSlide{i}.xml"] = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:notes xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}"><p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr><p:sp><p:nvSpPr><p:cNvPr id="2" name="Notes Placeholder"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr><p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:rPr lang="en-US"/><a:t>{esc(notes)}</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:notes>'''
            files[f"ppt/notesSlides/_rels/notesSlide{i}.xml.rels"] = _rels([
                ("rId1", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesMaster", "../notesMasters/notesMaster1.xml"),
                ("rId2", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide", f"../slides/slide{i}.xml"),
            ])
        files[f"ppt/slides/_rels/slide{i}.xml.rels"] = _rels(slide_rels)

    files["ppt/presentation.xml"] = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:presentation xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}"><p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst><p:sldIdLst>{''.join(f'<p:sldId id="{sid}" r:id="{rid}"/>' for sid, rid in sld_ids)}</p:sldIdLst><p:sldSz cx="{emu(slide_w)}" cy="{emu(slide_h)}" type="screen16x9"/><p:notesSz cx="6858000" cy="9144000"/><p:defaultTextStyle><a:defPPr><a:defRPr lang="en-US"/></a:defPPr></p:defaultTextStyle></p:presentation>'''
    for i in range(n):
        pass
    pres_rels.append(("rId" + str(n + 2), "http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme", "theme/theme1.xml"))
    pres_rels.append(("rId" + str(n + 3), "http://schemas.openxmlformats.org/officeDocument/2006/relationships/presProps", "presProps.xml"))
    pres_rels.append(("rId" + str(n + 4), "http://schemas.openxmlformats.org/officeDocument/2006/relationships/viewProps", "viewProps.xml"))
    pres_rels.append(("rId" + str(n + 5), "http://schemas.openxmlformats.org/officeDocument/2006/relationships/tableStyles", "tableStyles.xml"))
    pres_rels.append(("rId" + str(n + 6), "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesMaster", "notesMasters/notesMaster1.xml"))
    files["ppt/_rels/presentation.xml.rels"] = _rels(pres_rels)

    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
        for media_name, src in media.items():
            z.write(src, f"ppt/media/{media_name}")
    return {"slides": n, "media": len(media), "bytes": __import__("os").path.getsize(path)}


def _content_types(n, notes_set=None):
    overrides = [
        ("/ppt/presentation.xml", "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"),
        ("/ppt/slideMasters/slideMaster1.xml", "application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"),
        ("/ppt/slideLayouts/slideLayout1.xml", "application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"),
        ("/ppt/theme/theme1.xml", "application/vnd.openxmlformats-officedocument.theme+xml"),
        ("/ppt/presProps.xml", "application/vnd.openxmlformats-officedocument.presentationml.presProps+xml"),
        ("/ppt/viewProps.xml", "application/vnd.openxmlformats-officedocument.presentationml.viewProps+xml"),
        ("/ppt/tableStyles.xml", "application/vnd.openxmlformats-officedocument.presentationml.tableStyles+xml"),
        ("/ppt/notesMasters/notesMaster1.xml", "application/vnd.openxmlformats-officedocument.presentationml.notesMaster+xml"),
        ("/docProps/core.xml", "application/vnd.openxmlformats-package.core-properties+xml"),
        ("/docProps/app.xml", "application/vnd.openxmlformats-officedocument.extended-properties+xml"),
    ]
    for i in range(1, n + 1):
        overrides.append((f"/ppt/slides/slide{i}.xml", "application/vnd.openxmlformats-officedocument.presentationml.slide+xml"))
        if not notes_set or i in notes_set:
            overrides.append((f"/ppt/notesSlides/notesSlide{i}.xml", "application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"))
    body = "".join(f'<Override PartName="{p}" ContentType="{c}"/>' for p, c in overrides)
    return f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="{NS_CT}"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Default Extension="png" ContentType="image/png"/><Default Extension="jpeg" ContentType="image/jpeg"/><Default Extension="jpg" ContentType="image/jpeg"/><Default Extension="gif" ContentType="image/gif"/>{body}</Types>'''
