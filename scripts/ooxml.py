#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""无依赖 PPTX 生成器（纯标准库，zipfile + 字符串模板）。

用于没有 python-pptx 且无网络时，从 deck.json 生成可编辑 .pptx。
支持：标题/正文(项目符号)/图片/讲稿备注；16:9 与 4:3。

用法:
  ooxml.py build <deck.json> -o out.pptx [--ratio 16:9] [--no-notes]

deck.json 结构见 templates/deck_spec.schema.json。
"""
import argparse
import json
import os
import subprocess
import zipfile
from xml.sax.saxutils import escape

NS_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
NS_PKG = "http://schemas.openxmlformats.org/package/2006/content-types"

EMU16X, EMU16Y = 12192000, 6858000
EMU43X, EMU43Y = 9144000, 6858000

FONT = "Microsoft YaHei"
_CJK_CANDIDATES = [
    "Noto Sans CJK SC", "Noto Sans SC", "Noto Serif CJK SC",
    "WenQuanYi Micro Hei", "WenQuanYi Zen Hei", "Source Han Sans SC",
    "Microsoft YaHei", "SimHei", "SimSun", "PingFang SC", "Hiragino Sans GB",
]


def _choose_font(deck):
    """选择可用中文字体：deck meta.font > 环境变量 PPT_FONT > fc-list 探测 > 候选表。"""
    global FONT
    meta = deck.get("meta", {}) if isinstance(deck, dict) else {}
    cands = []
    if meta.get("font"):
        cands.append(str(meta["font"]))
    env = os.environ.get("PPT_FONT")
    if env:
        cands.append(env)
    cands += _CJK_CANDIDATES
    try:
        out = subprocess.run(["fc-list", ":lang=zh", "family"],
                             capture_output=True, text=True, timeout=30).stdout
        available = set()
        for line in out.splitlines():
            for fam in line.split(","):
                fam = fam.strip()
                if fam:
                    available.add(fam)
        for c in cands:
            if c in available:
                FONT = c
                return c
    except Exception:  # noqa: BLE001
        pass
    FONT = cands[0]
    return FONT


def _e(s):
    return escape(str(s), {'"': "&quot;"})


def _cjk_run(text, size=1800, bold=False, color="222222"):
    """生成一段 a:r。size 单位 1/100 pt。"""
    b = ' b="1"' if bold else ""
    return ('<a:r><a:rPr lang="zh-CN" altLang="en-US" sz="%d"%s>'
            '<a:solidFill><a:srgbClr val="%s"/></a:solidFill>'
            '<a:latin typeface="%s"/><a:ea typeface="%s"/></a:rPr>'
            '<a:t>%s</a:t></a:r>' % (size, b, color, FONT, FONT, _e(text)))


def _para(runs, bullet=False, align=None, space_after=400):
    attrs = (' algn="%s"' % align) if align else ""
    children = []
    if bullet:
        children.append('<a:buFont typeface="Arial"/><a:buChar char="&#8226;"/>')
    if space_after:
        children.append('<a:spcAft><a:spcPts val="%d"/></a:spcAft>' % space_after)
    ppr_xml = "<a:pPr%s>%s</a:pPr>" % (attrs, "".join(children))
    return "<a:p>%s%s</a:p>" % (ppr_xml, "".join(runs))


def _textbox(shape_id, name, x, y, cx, cy, paras, anchor="t", wrap="square"):
    body = "".join(paras)
    return (
        '<p:sp><p:nvSpPr><p:cNvPr id="%d" name="%s"/>'
        '<p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr><p:spPr>'
        '<a:xfrm><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
        '<a:noFill/><a:ln><a:noFill/></a:ln></p:spPr>'
        '<p:txBody><a:bodyPr wrap="%s" anchor="%s" rtlCol="0">'
        '<a:normAutofit fontScale="100000"/></a:bodyPr><a:lstStyle/>%s</p:txBody></p:sp>'
        % (shape_id, _e(name), x, y, cx, cy, wrap, anchor, body)
    )


def _pic(shape_id, name, rel_id, x, y, cx, cy):
    return (
        '<p:pic><p:nvPicPr><p:cNvPr id="%d" name="%s"/>'
        '<p:cNvPicPr><a:picLocks noChangeAspect="1"/></p:cNvPicPr><p:nvPr/></p:nvPicPr>'
        '<p:blipFill><a:blip r:embed="%s"/><a:stretch><a:fillRect/></a:stretch></p:blipFill>'
        '<p:spPr><a:xfrm><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr></p:pic>'
        % (shape_id, _e(name), rel_id, x, y, cx, cy)
    )


def _image_dimensions(path):
    """仅用标准库读取 PNG/JPEG 尺寸，供 contain 布局保持纵横比。"""
    import struct
    try:
        with open(path, "rb") as f:
            head = f.read(24)
            if head.startswith(b"\x89PNG\r\n\x1a\n") and len(head) >= 24:
                return struct.unpack(">II", head[16:24])
            if head.startswith(b"\xff\xd8"):
                f.seek(2)
                while True:
                    marker = f.read(2)
                    if len(marker) != 2 or marker[0] != 0xFF:
                        break
                    code = marker[1]
                    length_raw = f.read(2)
                    if len(length_raw) != 2:
                        break
                    length = struct.unpack(">H", length_raw)[0]
                    if code in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                        data = f.read(5)
                        h, w = struct.unpack(">HH", data[1:5])
                        return w, h
                    f.seek(length - 2, 1)
    except Exception:  # noqa: BLE001
        pass
    return None


def _fit_box(iw, ih, x, y, cx, cy):
    if not iw or not ih:
        return x, y, cx, cy
    scale = min(cx / iw, cy / ih)
    w, h = max(1, int(iw * scale)), max(1, int(ih * scale))
    return x + int((cx - w) / 2), y + int((cy - h) / 2), w, h


def _table(shape_id, name, x, y, cx, cy, data):
    headers = [str(v) for v in data.get("headers", [])]
    rows = [[str(v) for v in row] for row in data.get("rows", [])]
    if not headers or any(len(row) != len(headers) for row in rows):
        raise ValueError("表格 headers/rows 列数不一致")
    nrows, ncols = len(rows) + 1, len(headers)
    grid = "".join('<a:gridCol w="%d"/>' % int(cx / ncols) for _ in range(ncols))
    all_rows = [headers] + rows
    tr_xml = []
    for r, row in enumerate(all_rows):
        cells = []
        for text in row:
            cells.append(
                '<a:tc><a:txBody><a:bodyPr/><a:lstStyle/><a:p>%s</a:p></a:txBody>'
                '<a:tcPr marL="45720" marR="45720" marT="22860" marB="22860">'
                '<a:solidFill><a:srgbClr val="%s"/></a:solidFill></a:tcPr></a:tc>'
                % (_para([_cjk_run(text, 1200, bold=(r == 0))]),
                   "D9E2F3" if r == 0 else "FFFFFF"))
        tr_xml.append('<a:tr h="%d">%s</a:tr>' % (int(cy / nrows), "".join(cells)))
    return (
        '<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="%d" name="%s"/>'
        '<p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr>'
        '<p:xfrm><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></p:xfrm>'
        '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table">'
        '<a:tbl><a:tblPr firstRow="1" bandRow="1"/><a:tblGrid>%s</a:tblGrid>%s</a:tbl>'
        '</a:graphicData></a:graphic></p:graphicFrame>'
        % (shape_id, _e(name), x, y, cx, cy, grid, "".join(tr_xml)))


def _slide_xml(slide, sx, sy, rels):
    """返回 (slide.xml, rels_dict)。rels_dict: rId -> (target, type, external?)"""
    kind = slide.get("kind", "content")
    title = slide.get("title", "")
    bullets = slide.get("bullets", []) or []
    image = slide.get("image")
    shapes = []
    shape_id = 2  # 根 spTree 已使用 id=1
    rels = {}

    if kind == "title":
        # 居中大标题 + 副标题
        shapes.append(_textbox(shape_id, "Title", 800000, int(sy * 0.32), sx - 1600000, 1600000,
                               [_para([_cjk_run(title, 4400, True, "1F3864")])], anchor="ctr"))
        shape_id += 1
        sub = slide.get("subtitle") or ""
        if sub:
            shapes.append(_textbox(shape_id, "Subtitle", 800000, int(sy * 0.55), sx - 1600000, 900000,
                                   [_para([_cjk_run(sub, 2000, False, "595959")])], anchor="ctr"))
            shape_id += 1
    else:
        # 标题条
        title_paras = [_para([_cjk_run(title, 2800, True, "1F3864")])]
        shapes.append(_textbox(shape_id, "Title", 600000, 350000, sx - 1200000, 1000000,
                               title_paras, anchor="t"))
        shape_id += 1
        # 正文区
        body_paras = [_para([_cjk_run(b, 1800)], bullet=True) for b in bullets]
        if not body_paras:
            body_paras = [_para([_cjk_run("", 1800)])]
        shapes.append(_textbox(shape_id, "Body", 600000, 1450000, sx - 1200000, 2400000,
                               body_paras, anchor="t"))
        shape_id += 1
        # 图片/表格置于正文下方；多图网格、图片等比 contain。
        items = []
        if isinstance(image, dict):
            items.append(image)
        items.extend(x for x in (slide.get("images") or []) if isinstance(x, dict))
        table = slide.get("table")
        visual_y, visual_h = 3900000, max(500000, sy - 4400000)
        visual_x, visual_w = 600000, sx - 1200000
        if items and table:
            visual_w = int(visual_w / 2) - 60000
        if items:
            cols = 1 if len(items) == 1 else 2
            rows = (len(items) + cols - 1) // cols
            gap = 60000
            cell_w = int((visual_w - gap * (cols - 1)) / cols)
            cell_h = int((visual_h - gap * (rows - 1)) / rows)
            for item in items:
                path = item.get("path")
                if not path or not os.path.isfile(path):
                    raise FileNotFoundError("图片不存在: %s" % path)
                idx = len(rels)
                rn = "rId%d" % (idx + 1)
                rels[rn] = (path, "image")
                col, row = idx % cols, idx // cols
                x = visual_x + col * (cell_w + gap)
                y = visual_y + row * (cell_h + gap)
                dims = _image_dimensions(path)
                px, py, pw, ph = _fit_box(dims[0] if dims else None,
                                         dims[1] if dims else None, x, y, cell_w, cell_h)
                shapes.append(_pic(shape_id, "Picture %d" % (idx + 1), rn, px, py, pw, ph))
                shape_id += 1
        if isinstance(table, dict):
            tx = visual_x + visual_w + 120000 if items else visual_x
            tw = visual_w if items else visual_w
            shapes.append(_table(shape_id, "Table", tx, visual_y, tw, visual_h, table))
            shape_id += 1
        source = slide.get("source") if isinstance(slide.get("source"), dict) else {}
        if source.get("locator"):
            shapes.append(_textbox(shape_id, "Source", 600000, sy - 420000,
                                   sx - 1200000, 260000,
                                   [_para([_cjk_run("来源：%s" % source["locator"], 1000,
                                                    color="595959")])]))
            shape_id += 1

    tree = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:sld xmlns:a="%s" xmlns:r="%s" xmlns:p="%s">'
        '<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/>'
        '<p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>%s</p:spTree></p:cSld>'
        '<p:clrMapOvr><a:overrideClrMapping bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" '
        'accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" '
        'accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
        '</p:clrMapOvr></p:sld>' % (NS_A, NS_R, NS_P, "".join(shapes))
    )
    return tree, rels


def _notes_xml(slide):
    notes = slide.get("notes", "") or ""
    source = slide.get("source") if isinstance(slide.get("source"), dict) else {}
    evidence = []
    if source.get("locator"):
        evidence.append("证据定位：%s" % source["locator"])
    if source.get("page"):
        evidence.append("论文页码：%s" % source["page"])
    if source.get("quote"):
        evidence.append("原文：%s" % source["quote"])
    if evidence:
        notes = (notes.strip() + "\n\n" if notes.strip() else "") + "\n".join(evidence)
    paras = []
    for line in notes.split("\n"):
        paras.append(_para([_cjk_run(line, 1400)]))
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:notes xmlns:a="%s" xmlns:r="%s" xmlns:p="%s">'
        '<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/>'
        '<p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>'
        '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Notes Placeholder 2"/>'
        '<p:cNvSpPr txBox="1"/><p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr>'
        '<p:spPr/><p:txBody><a:bodyPr/><a:lstStyle/>%s</p:txBody></p:sp>'
        '</p:spTree></p:cSld>'
        '<p:clrMapOvr><a:overrideClrMapping bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" '
        'accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" '
        'accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
        '</p:clrMapOvr></p:notes>' % (NS_A, NS_R, NS_P, "".join(paras))
    )


THEME = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<a:theme xmlns:a="%s" name="Paper2PPT">'
    '<a:themeElements>'
    '<a:clrScheme name="Office"><a:dk1><a:sysClr val="windowText" lastClr="000000"/></a:dk1>'
    '<a:lt1><a:sysClr val="window" lastClr="FFFFFF"/></a:lt1>'
    '<a:dk2><a:srgbClr val="1F3864"/></a:dk2><a:lt2><a:srgbClr val="EEECE1"/></a:lt2>'
    '<a:accent1><a:srgbClr val="4472C4"/></a:accent1>'
    '<a:accent2><a:srgbClr val="ED7D31"/></a:accent2>'
    '<a:accent3><a:srgbClr val="A5A5A5"/></a:accent3>'
    '<a:accent4><a:srgbClr val="FFC000"/></a:accent4>'
    '<a:accent5><a:srgbClr val="5B9BD5"/></a:accent5>'
    '<a:accent6><a:srgbClr val="70AD47"/></a:accent6>'
    '<a:hlink><a:srgbClr val="0563C1"/></a:hlink>'
    '<a:folHlink><a:srgbClr val="954F72"/></a:folHlink></a:clrScheme>'
    '<a:fontScheme name="Office"><a:majorFont><a:latin typeface="Calibri Light"/>'
    '<a:ea typeface="%s"/><a:cs typeface=""/></a:majorFont>'
    '<a:minorFont><a:latin typeface="Calibri"/><a:ea typeface="%s"/><a:cs typeface=""/>'
    '</a:minorFont></a:fontScheme>'
    '<a:fmtScheme name="Office"><a:fillStyleLst>'
    '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    '<a:gradFill rotWithShape="1"><a:gsLst><a:gs pos="0"><a:schemeClr val="phClr"><a:tint val="50000"/>'
    '<a:satMod val="300000"/></a:schemeClr></a:gs><a:gs pos="100000"><a:schemeClr val="phClr">'
    '<a:shade val="100000"/><a:satMod val="200000"/></a:schemeClr></a:gs></a:gsLst>'
    '<a:lin ang="16200000" scaled="1"/></a:gradFill>'
    '<a:gradFill rotWithShape="1"><a:gsLst><a:gs pos="0"><a:schemeClr val="phClr"><a:tint val="100000"/>'
    '<a:shade val="100000"/><a:satMod val="130000"/></a:schemeClr></a:gs>'
    '<a:gs pos="100000"><a:schemeClr val="phClr"><a:tint val="50000"/><a:shade val="100000"/>'
    '<a:satMod val="350000"/></a:schemeClr></a:gs></a:gsLst>'
    '<a:lin ang="16200000" scaled="0"/></a:gradFill></a:fillStyleLst>'
    '<a:lnStyleLst><a:ln w="9525" cap="flat" cmpd="sng" algn="ctr">'
    '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    '<a:prstDash val="solid"/></a:ln>'
    '<a:ln w="25400" cap="flat" cmpd="sng" algn="ctr"><a:solidFill>'
    '<a:schemeClr val="phClr"/></a:solidFill><a:prstDash val="solid"/></a:ln>'
    '<a:ln w="38100" cap="flat" cmpd="sng" algn="ctr"><a:solidFill>'
    '<a:schemeClr val="phClr"/></a:solidFill><a:prstDash val="solid"/></a:ln></a:lnStyleLst>'
    '<a:effectStyleLst><a:effectStyle><a:effectLst/></a:effectStyle>'
    '<a:effectStyle><a:effectLst/></a:effectStyle>'
    '<a:effectStyle><a:effectLst/></a:effectStyle></a:effectStyleLst>'
    '<a:bgFillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    '<a:gradFill rotWithShape="1"><a:gsLst><a:gs pos="0"><a:schemeClr val="phClr"><a:tint val="40000"/>'
    '<a:satMod val="350000"/></a:schemeClr></a:gs><a:gs pos="100000"><a:schemeClr val="phClr">'
    '<a:shade val="200000"/><a:satMod val="200000"/></a:schemeClr></a:gs></a:gsLst>'
    '<a:path path="circle"><a:fillToRect l="50000" t="-80000" r="50000" b="180000"/></a:path>'
    '</a:gradFill><a:gradFill rotWithShape="1"><a:gsLst><a:gs pos="0"><a:schemeClr val="phClr">'
    '<a:tint val="80000"/><a:satMod val="300000"/></a:schemeClr></a:gs>'
    '<a:gs pos="100000"><a:schemeClr val="phClr"><a:shade val="300000"/><a:satMod val="200000"/>'
    '</a:schemeClr></a:gs></a:gsLst><a:path path="circle"><a:fillToRect l="50000" t="-80000" r="50000" b="180000"/>'
    '</a:path></a:gradFill></a:bgFillStyleLst></a:fmtScheme>'
    '</a:themeElements><a:objectDefaults/><a:extraClrSchemeLst/></a:theme>'
) % (NS_A, FONT, FONT)


CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="%s">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Default Extension="png" ContentType="image/png"/>'
    '<Default Extension="jpg" ContentType="image/jpeg"/>'
    '<Default Extension="jpeg" ContentType="image/jpeg"/>'
    '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
    '<Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"/>'
    '<Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>'
    '<Override PartName="/ppt/notesMasters/notesMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.notesMaster+xml"/>'
    '%s'
    '</Types>'
)


def _rel(id_, type_, target):
    return ('<Relationship Id="%s" Type="%s" Target="%s"/>' % (id_, type_, target))


def build(deck, out_path, ratio="16:9", notes=True):
    _choose_font(deck)
    slides = deck.get("slides", []) if isinstance(deck, dict) else deck
    sx, sy = (EMU16X, EMU16Y) if ratio == "16:9" else (EMU43X, EMU43Y)

    parts = {}
    # content types: slides + notesSlides
    overrides = []
    rels_pres = []
    slide_rels = []  # (slide xml, slide rels dict, notes xml)
    media_files = {}

    for i, slide in enumerate(slides):
        n = i + 1
        xml, srels = _slide_xml(slide, sx, sy, media_files)
        parts["ppt/slides/slide%d.xml" % n] = xml
        overrides.append('<Override PartName="/ppt/slides/slide%d.xml" '
                         'ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>' % n)
        # slide rels
        srels_xml = []
        rid = 1
        for key, (path, typ) in srels.items():
            if typ == "image":
                ext = os.path.splitext(path)[1].lower().lstrip(".")
                mtype = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"
                target = "../media/image%d.%s" % (n, ext)
                srels_xml.append(_rel("rId%d" % rid, mtype, target))
                media_files["ppt/media/image%d.%s" % (n, ext)] = path
                rid += 1
        if notes:
            parts["ppt/notesSlides/notesSlide%d.xml" % n] = _notes_xml(slide)
            srels_xml.append(_rel(
                "rId%d" % rid,
                "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide",
                "../notesSlides/notesSlide%d.xml" % n))
            rid += 1
            overrides.append('<Override PartName="/ppt/notesSlides/notesSlide%d.xml" '
                             'ContentType="application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"/>' % n)
            # notes slide rels
            parts["ppt/notesSlides/_rels/notesSlide%d.xml.rels" % n] = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                + _rel("rId1", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesMaster",
                       "../notesMasters/notesMaster1.xml")
                + _rel("rId2", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide",
                       "../slides/slide%d.xml" % n)
                + '</Relationships>')
        srels_xml.append(_rel(
            "rId%d" % rid,
            "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout",
            "../slideLayouts/slideLayout1.xml"))
        rid += 1
        parts["ppt/slides/_rels/slide%d.xml.rels" % n] = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(srels_xml) + '</Relationships>')
        rels_pres.append(_rel("rId%d" % (10 + i),
                              "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide",
                              "slides/slide%d.xml" % n))

    # presentation parts
    sldIdLst = "".join(
        '<p:sldId id="%d" r:id="rId%d"/>' % (256 + i, 10 + i) for i in range(len(slides)))
    sldSz = '<p:sldSz cx="%d" cy="%d"/>' % (sx, sy)
    parts["ppt/presentation.xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:presentation xmlns:a="%s" xmlns:r="%s" xmlns:p="%s">'
        '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
        '%s<p:sldIdLst>%s</p:sldIdLst>'
        '<p:notesMasterIdLst><p:notesMasterId r:id="rId5"/></p:notesMasterIdLst>'
        '<p:notesSz cx="6858000" cy="9144000"/>'
        '<p:defaultTextStyle><a:lvl1pPr marL="0" algn="l"><a:defRPr sz="1800"><a:latin typeface="%s"/>'
        '<a:ea typeface="%s"/></a:defRPr></a:lvl1pPr></p:defaultTextStyle>'
        '</p:presentation>'
        % (NS_A, NS_R, NS_P, sldSz, sldIdLst, FONT, FONT))

    parts["ppt/_rels/presentation.xml.rels"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + _rel("rId1", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster",
               "slideMasters/slideMaster1.xml")
        + _rel("rId2", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/presProps",
               "presProps.xml")
        + _rel("rId3", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/viewProps",
               "viewProps.xml")
        + _rel("rId4", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme",
               "theme/theme1.xml")
        + _rel("rId5", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesMaster",
               "notesMasters/notesMaster1.xml")
        + "".join(rels_pres) + '</Relationships>')

    parts["ppt/presProps.xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:presentationPr xmlns:a="%s" xmlns:r="%s" xmlns:p="%s"/>' % (NS_A, NS_R, NS_P))
    parts["ppt/viewProps.xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:viewPr xmlns:a="%s" xmlns:r="%s" xmlns:p="%s"><p:normalViewPr>'
        '<p:restoredLeft sz="15620"/><p:restoredTop sz="45200"/>'
        '</p:normalViewPr><p:slideViewPr><p:cSldViewPr><p:cViewPr varScale="1">'
        '<p:scale><a:sx n="100" d="100"/><a:sy n="100" d="100"/></p:scale></p:cViewPr>'
        '</p:cSldViewPr></p:slideViewPr><p:notesTextViewPr><p:cViewPr><p:scale>'
        '<a:sx n="100" d="100"/><a:sy n="100" d="100"/></p:scale></p:cViewPr></p:notesTextViewPr>'
        '</p:viewPr>' % (NS_A, NS_R, NS_P))

    # master + layout
    parts["ppt/slideMasters/slideMaster1.xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:sldMaster xmlns:a="%s" xmlns:r="%s" xmlns:p="%s">'
        '<p:cSld><p:bg><p:bgPr><a:solidFill><a:srgbClr val="FFFFFF"/></a:solidFill>'
        '<a:effectLst/></p:bgPr></p:bg><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/>'
        '<p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>'
        '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Title Placeholder 1"/><p:cNvSpPr/>'
        '<p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/>'
        '<a:lstStyle/><a:p><a:pPr/></a:p></p:txBody></p:sp>'
        '<p:sp><p:nvSpPr><p:cNvPr id="3" name="Text Placeholder 2"/><p:cNvSpPr/>'
        '<p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr><p:spPr/><p:txBody>'
        '<a:bodyPr/><a:lstStyle/><a:p><a:pPr/></a:p></p:txBody></p:sp>'
        '</p:spTree></p:cSld><p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" '
        'accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" '
        'accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
        '<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst>'
        '<p:txStyles><p:titleStyle/><p:bodyStyle/><p:otherStyle/></p:txStyles></p:sldMaster>'
        % (NS_A, NS_R, NS_P))
    parts["ppt/slideMasters/_rels/slideMaster1.xml.rels"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + _rel("rId1", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout",
               "../slideLayouts/slideLayout1.xml")
        + _rel("rId2", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme",
               "../theme/theme1.xml")
        + '</Relationships>')
    parts["ppt/slideLayouts/slideLayout1.xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:sldLayout xmlns:a="%s" xmlns:r="%s" xmlns:p="%s" type="blank" preserve="1">'
        '<p:cSld name="Blank"><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/>'
        '<p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/></p:spTree></p:cSld>'
        '<p:clrMapOvr><a:overrideClrMapping bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" '
        'accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" '
        'accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/></p:clrMapOvr>'
        '</p:sldLayout>' % (NS_A, NS_R, NS_P))
    parts["ppt/slideLayouts/_rels/slideLayout1.xml.rels"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + _rel("rId1", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster",
               "../slideMasters/slideMaster1.xml")
        + '</Relationships>')
    parts["ppt/theme/theme1.xml"] = THEME.replace(
        'typeface="Microsoft YaHei"', 'typeface="%s"' % _e(FONT))

    # notes master
    parts["ppt/notesMasters/notesMaster1.xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:notesMaster xmlns:a="%s" xmlns:r="%s" xmlns:p="%s">'
        '<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/>'
        '<p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>'
        '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Slide Image Placeholder 1"/><p:cNvSpPr/>'
        '<p:nvPr><p:ph type="sldImg" idx="1"/></p:nvPr></p:nvSpPr><p:spPr/>'
        '<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:pPr/></a:p></p:txBody></p:sp>'
        '<p:sp><p:nvSpPr><p:cNvPr id="3" name="Body Placeholder 2"/><p:cNvSpPr/>'
        '<p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr><p:spPr/>'
        '<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:pPr/></a:p></p:txBody></p:sp>'
        '</p:spTree></p:cSld>'
        '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" '
        'accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" '
        'accent6="accent6" hlink="hlink" folHlink="folHlink"/></p:notesMaster>'
        % (NS_A, NS_R, NS_P))
    parts["ppt/notesMasters/_rels/notesMaster1.xml.rels"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + _rel("rId1", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme",
               "../theme/theme1.xml")
        + '</Relationships>')

    # content types
    parts["[Content_Types].xml"] = CONTENT_TYPES % (NS_PKG, "".join(overrides))
    parts["_rels/.rels"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + _rel("rId1", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument",
               "ppt/presentation.xml")
        + _rel("rId2", "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties",
               "docProps/core.xml")
        + _rel("rId3", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties",
               "docProps/app.xml")
        + '</Relationships>')
    parts["docProps/core.xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
        'xmlns:dcmitype="http://purl.org/dc/dcmitype/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        '<dc:title>%s</dc:title><dc:creator>paper-to-academic-ppt</dc:creator>'
        '<cp:lastModifiedBy>paper-to-academic-ppt</cp:lastModifiedBy></cp:coreProperties>'
        % _e(deck.get("meta", {}).get("title", "") if isinstance(deck, dict) else ""))
    parts["docProps/app.xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties" '
        'xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes">'
        '<Application>paper-to-academic-ppt</Application>'
        '<Slides>%d</Slides><Notes>%d</Notes></Properties>'
        % (len(slides), len(slides) if notes else 0))

    # 写入 zip
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, content in parts.items():
            z.writestr(name, content)
        for media_name, media_path in media_files.items():
            z.write(media_path, media_name)
    return out_path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["build"])
    ap.add_argument("deck")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--ratio", default="16:9", choices=["16:9", "4:3"])
    ap.add_argument("--no-notes", action="store_true")
    args = ap.parse_args()
    with open(args.deck, "r", encoding="utf-8") as f:
        deck = json.load(f)
    out = build(deck, args.out, ratio=args.ratio, notes=not args.no_notes)
    print("已生成 %s（%d 页）" % (out, len(deck.get("slides", []))))


if __name__ == "__main__":
    main()
