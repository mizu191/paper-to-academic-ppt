#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""deck.json → 可编辑 PPTX；支持真实模板与起始 deck 的编辑/适配。

用法:
  deck.py inspect <template-or-deck.pptx> [--json]
  deck.py build <deck.json> -o out.pptx [--template t.pptx] [--start-deck old.pptx]
                [--ratio 16:9] [--no-notes] [--check] [--report build_report.json]
  deck.py check <out.pptx> [--deck deck.json] [--json]
  deck.py evidence <deck.json> [--map-out content_map.json] [--quotes-out quotes.json]

核心约束：模板只提供 master/layout/theme 时移除其示例页；起始 deck 默认按 target
编辑原页，不盲目追加。模板模式继承占位符样式，不写入硬编码标题颜色/字号。
"""
import argparse
import hashlib
import json
import math
import os
import posixpath
import sys
import zipfile
from xml.etree import ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import layout as layout_planner
OPTIONAL_KINDS = {"title", "section", "thankyou"}
FOOTER_TYPES = {"DATE", "FOOTER", "SLIDE_NUMBER"}


def has_pptx():
    try:
        import pptx  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def slides_of(deck):
    return deck.get("slides", []) if isinstance(deck, dict) else deck


def _enum_name(value):
    return str(value).split(" ")[0].split(".")[-1].upper()


def _ph_type(shape):
    try:
        return _enum_name(shape.placeholder_format.type)
    except Exception:  # noqa: BLE001
        return ""


def _is_title(shape):
    return _ph_type(shape) in {"TITLE", "CENTER_TITLE"}


def _is_body(shape):
    return _ph_type(shape) in {"BODY", "OBJECT", "TEXT", "PICTURE", "TABLE", "CHART", "MEDIA"}


def _set_run_font(run, name):
    from pptx.oxml.ns import qn
    run.font.name = name
    rpr = run._r.get_or_add_rPr()
    ea = rpr.find(qn("a:ea"))
    if ea is None:
        ea = rpr.makeelement(qn("a:ea"), {})
        rpr.append(ea)
    ea.set("typeface", name)


def _style_text_frame(tf, size, font, title=False):
    from pptx.util import Pt
    from pptx.dml.color import RGBColor
    for p in tf.paragraphs:
        for run in p.runs:
            run.font.size = Pt(size)
            if title:
                run.font.bold = True
                run.font.color.rgb = RGBColor(0x1F, 0x38, 0x64)
            if font:
                _set_run_font(run, font)


def _all_layouts(prs):
    return [layout for master in prs.slide_masters for layout in master.slide_layouts]


def _choose_layout(prs, spec):
    layouts = _all_layouts(prs)
    if not layouts:
        raise ValueError("模板没有可用 slide layout")
    requested = spec.get("layout")
    if isinstance(requested, int):
        if requested < 0 or requested >= len(layouts):
            raise ValueError("layout 索引越界: %s" % requested)
        return layouts[requested]
    if isinstance(requested, str) and requested.strip():
        for layout in layouts:
            if layout.name == requested:
                return layout
        raise ValueError("找不到 layout: %s" % requested)

    kind = spec.get("kind", "content")
    def score(layout):
        types = [_ph_type(ph) for ph in layout.placeholders]
        name = (layout.name or "").lower()
        value = 0
        if kind == "title":
            value += 8 if "CENTER_TITLE" in types else 0
            value += 4 if "TITLE" in types else 0
            value += 3 if "SUBTITLE" in types else 0
            value += 2 if "title" in name or "标题" in name else 0
        elif kind == "section":
            value += 5 if "TITLE" in types else 0
            value += 3 if "section" in name or "节" in name else 0
        else:
            value += 5 if "TITLE" in types or "CENTER_TITLE" in types else -8
            value += 5 if any(t in types for t in ("BODY", "OBJECT", "TEXT")) else 0
            if spec.get("image") or spec.get("images"):
                value += 2 if "PICTURE" in types else 0
            value += 2 if "content" in name or "内容" in name else 0
            value -= 6 if not types else 0
        return value
    return max(layouts, key=score)


def _remove_shape(shape):
    shape._element.getparent().remove(shape._element)


def _clear_for_replace(slide):
    for shape in list(slide.shapes):
        if shape.is_placeholder:
            if _is_title(shape) or _is_body(shape) or _ph_type(shape) in FOOTER_TYPES:
                continue
        _remove_shape(shape)


def _remove_unused_placeholders(slide):
    for shape in list(slide.shapes):
        if not shape.is_placeholder or _ph_type(shape) in FOOTER_TYPES or _is_title(shape):
            continue
        if getattr(shape, "has_text_frame", False) and not shape.text_frame.text.strip():
            _remove_shape(shape)
        elif not getattr(shape, "has_text_frame", False) and _is_body(shape):
            _remove_shape(shape)


def _body_shape(slide):
    for shape in slide.shapes:
        if shape.is_placeholder and _is_body(shape) and getattr(shape, "has_text_frame", False):
            return shape
    return None


def _content_shape(slide):
    for shape in slide.shapes:
        if shape.is_placeholder and _is_body(shape):
            return shape
    return None


def _default_regions(prs):
    margin = int(prs.slide_width * 0.045)
    title = (margin, int(prs.slide_height * 0.04), prs.slide_width - 2 * margin,
             int(prs.slide_height * 0.13))
    body = (margin, int(prs.slide_height * 0.21), prs.slide_width - 2 * margin,
            int(prs.slide_height * 0.69))
    return title, body


def _fill_title(slide, spec, prs, inherit, font, report):
    title = spec.get("title", "")
    shape = slide.shapes.title
    if shape is None:
        shape = next((s for s in slide.shapes if s.is_placeholder and _is_title(s)), None)
    if shape is not None:
        shape.text = title
        if not inherit:
            _style_text_frame(shape.text_frame, 40 if spec.get("kind") == "title" else 28,
                              font, title=True)
        return
    box, _ = _default_regions(prs)
    shape = slide.shapes.add_textbox(*box)
    shape.name = "Title"
    shape.text = title
    _style_text_frame(shape.text_frame, 40 if spec.get("kind") == "title" else 28,
                      font, title=True)
    report["warnings"].append("%s: layout 无标题占位符，已添加文本框" % spec.get("id", "?"))


def _fill_subtitle(slide, spec, prs, inherit, font, report):
    if "subtitle" not in spec:
        return
    shape = next((s for s in slide.shapes if s.is_placeholder and _ph_type(s) == "SUBTITLE"), None)
    created = shape is None
    if created:
        title = slide.shapes.title
        if title is not None:
            box = (title.left, title.top + title.height, title.width, int(prs.slide_height * 0.10))
        else:
            box = _default_regions(prs)[0]
        shape = slide.shapes.add_textbox(*box)
        shape.name = "Subtitle"
        report["warnings"].append("%s: layout 无副标题占位符，已添加文本框" % spec.get("id", "?"))
    shape.text = spec.get("subtitle") or ""
    if created or not inherit:
        _style_text_frame(shape.text_frame, 20, font)


def _fill_bullets(slide, spec, shape, box, inherit, font):
    bullets = spec.get("bullets")
    if bullets is None:
        return box
    bullets = [str(x) for x in bullets]
    if len(bullets) > 5:
        raise ValueError("%s: bullets 超过 5 条" % spec.get("id", "?"))
    if shape is None or not getattr(shape, "has_text_frame", False):
        shape = slide.shapes.add_textbox(*box)
    else:
        shape.left, shape.top, shape.width, shape.height = box
    tf = shape.text_frame
    tf.clear()
    tf.word_wrap = True
    for i, text in enumerate(bullets):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.text = text
        p.level = 0
    if not inherit:
        _style_text_frame(tf, 18, font)
    return box


def _image_items(spec):
    items = []
    if isinstance(spec.get("image"), dict):
        items.append(spec["image"])
    if isinstance(spec.get("images"), list):
        items.extend(x for x in spec["images"] if isinstance(x, dict))
    return items


def _image_size(path):
    from PIL import Image
    with Image.open(path) as im:
        return im.size


def _small_text(slide, text, box, font, size=10):
    from pptx.util import Pt
    from pptx.dml.color import RGBColor
    shape = slide.shapes.add_textbox(*box)
    tf = shape.text_frame
    tf.word_wrap = True
    tf.text = text
    for p in tf.paragraphs:
        for run in p.runs:
            run.font.size = Pt(size)
            run.font.color.rgb = RGBColor(0x59, 0x59, 0x59)
            if font:
                _set_run_font(run, font)
    return shape


def _add_images(slide, spec, items, box, font, report):
    if not items:
        return
    from pptx.util import Inches
    left, top, width, height = [int(x) for x in box]
    caption_h = int(Inches(0.32)) if any(x.get("caption") for x in items) else 0
    n = len(items)
    cols = 1 if n == 1 else (2 if n <= 4 else 3)
    rows = int(math.ceil(n / cols))
    gap = int(Inches(0.10))
    cell_w = int((width - gap * (cols - 1)) / cols)
    cell_h = int((height - gap * (rows - 1)) / rows)
    for i, item in enumerate(items):
        path = item.get("path")
        sid = spec.get("id", "?")
        if not path or not os.path.isfile(path) or os.path.getsize(path) == 0:
            report["problems"].append("%s: 图片缺失或为空: %s" % (sid, path))
            continue
        try:
            iw, ih = _image_size(path)
            col, row = i % cols, i // cols
            x = left + col * (cell_w + gap)
            y = top + row * (cell_h + gap)
            image_h = max(1, cell_h - (caption_h if item.get("caption") else 0))
            scale = min(cell_w / iw, image_h / ih)
            w, h = max(1, int(iw * scale)), max(1, int(ih * scale))
            px, py = x + int((cell_w - w) / 2), y + int((image_h - h) / 2)
            slide.shapes.add_picture(path, px, py, width=w, height=h)
            report["images_inserted"] += 1
            if item.get("caption"):
                caption = str(item["caption"])
                if item.get("kind"):
                    caption += " [%s]" % item["kind"]
                _small_text(slide, caption, (x, y + image_h, cell_w, caption_h), font)
        except Exception as e:  # noqa: BLE001
            report["problems"].append("%s: 图片插入失败 %s: %s" % (sid, path, e))


def _add_table(slide, spec, data, box, font, inherit, report):
    if not isinstance(data, dict):
        return
    headers = [str(x) for x in data.get("headers", [])]
    rows = [[str(x) for x in row] for row in data.get("rows", [])]
    if not headers:
        report["problems"].append("%s: 表格缺少 headers" % spec.get("id", "?"))
        return
    for i, row in enumerate(rows):
        if len(row) != len(headers):
            report["problems"].append("%s: 表格第 %d 行列数 %d != %d" %
                                      (spec.get("id", "?"), i + 1, len(row), len(headers)))
            return
    if len(rows) > 8 or len(headers) > 6:
        report["warnings"].append("%s: 大表格应在 deck spec 拆页或提炼" % spec.get("id", "?"))
    shape = slide.shapes.add_table(len(rows) + 1, len(headers), *box)
    table = shape.table
    for c, text in enumerate(headers):
        table.cell(0, c).text = text
    for r, row in enumerate(rows, 1):
        for c, text in enumerate(row):
            table.cell(r, c).text = text
    if not inherit:
        from pptx.util import Pt
        size = 14 if len(rows) <= 5 else 11
        for r in range(len(rows) + 1):
            for c in range(len(headers)):
                for p in table.cell(r, c).text_frame.paragraphs:
                    for run in p.runs:
                        run.font.size = Pt(size)
                        run.font.bold = (r == 0)
                        if font:
                            _set_run_font(run, font)
    report["tables_inserted"] += 1


def _notes_text(spec):
    parts = []
    if str(spec.get("notes", "")).strip():
        parts.append(str(spec["notes"]).strip())
    source = spec.get("source") if isinstance(spec.get("source"), dict) else {}
    references = [source] + [x for x in (spec.get("claims") or []) if isinstance(x, dict)]
    evidence = []
    for index, reference in enumerate(references):
        prefix = "证据" if index == 0 else "论断%d证据" % (index + 1)
        if reference.get("locator"):
            evidence.append(prefix + "定位：%s" % reference["locator"])
        if reference.get("page"):
            evidence.append(prefix + "页码：%s" % reference["page"])
        if reference.get("quote"):
            evidence.append(prefix + "原文：%s" % reference["quote"])
        if reference.get("transcription"):
            evidence.append(prefix + "视觉转录：%s" % reference["transcription"])
    if spec.get("derivation"):
        derivation = spec["derivation"]
        if isinstance(derivation, dict) and derivation.get("expression"):
            evidence.append("派生计算：%s" % derivation["expression"])
    if spec.get("uncertainty"):
        evidence.append("不确定性：%s" % spec["uncertainty"])
    if evidence:
        parts.append("\n".join(evidence))
    return "\n\n".join(parts)


def _populate_slide(slide, spec, prs, inherit, font, report):
    _fill_title(slide, spec, prs, inherit, font, report)
    _fill_subtitle(slide, spec, prs, inherit, font, report)
    body = _body_shape(slide)
    content = _content_shape(slide)
    _, default_body = _default_regions(prs)
    box = (content.left, content.top, content.width, content.height) if content is not None else default_body
    left, top, width, height = [int(x) for x in box]
    source = spec.get("source") if isinstance(spec.get("source"), dict) else {}
    locators = list(dict.fromkeys([str(x.get("locator")) for x in
                                   [source] + [c for c in (spec.get("claims") or []) if isinstance(c, dict)]
                                   if x.get("locator")]))
    source_h = int(prs.slide_height * 0.04) if locators else 0
    height -= source_h
    items = _image_items(spec)
    aspects = []
    for item in items:
        try:
            iw, ih = _image_size(item.get("path"))
            if ih:
                aspects.append(iw / ih)
        except Exception:  # validation reports the actual missing/invalid image
            pass
    plan = layout_planner.plan(spec, (left, top, width, height), aspects)
    if plan["text_box"] is not None:
        _fill_bullets(slide, spec, body, plan["text_box"], inherit, font)
    if items:
        _add_images(slide, spec, items, plan["image_box"], font, report)
    if spec.get("table"):
        _add_table(slide, spec, spec["table"], plan["table_box"], font, inherit, report)
    for warning in plan["warnings"]:
        report["warnings"].append("%s: %s" % (spec.get("id", "?"), warning))
    if locators:
        label = "来源：%s" % "；".join(locators[:3])
        if source.get("page"):
            label += "；论文 p.%s" % source["page"]
        _small_text(slide, label, (left, top + height, width, source_h), font)
    _remove_unused_placeholders(slide)
    note_text = _notes_text(spec)
    if note_text:
        slide.notes_slide.notes_text_frame.text = note_text
        report["notes_written"] += 1
    elif spec.get("kind", "content") not in OPTIONAL_KINDS and spec.get("op") != "keep":
        report["problems"].append("%s: 内容页缺少讲稿备注" % spec.get("id", "?"))
    report["slides_written"].append({"id": spec.get("id"), "title": spec.get("title"),
                                     "layout": slide.slide_layout.name,
                                     "arrangement": plan["arrangement"],
                                     "has_source": bool(source.get("locator"))})


def _remove_all_slides(prs):
    for sld_id in list(prs.slides._sldIdLst):
        prs.part.drop_rel(sld_id.rId)
        prs.slides._sldIdLst.remove(sld_id)


def _delete_slide(prs, slide):
    target_id = slide.slide_id
    for sld_id in list(prs.slides._sldIdLst):
        if int(sld_id.id) == int(target_id):
            prs.part.drop_rel(sld_id.rId)
            prs.slides._sldIdLst.remove(sld_id)
            return
    raise ValueError("找不到待删除 slide_id=%s" % target_id)


def _move_last_slide(prs, after):
    sld_id = prs.slides._sldIdLst[-1]
    prs.slides._sldIdLst.remove(sld_id)
    index = max(0, min(len(prs.slides._sldIdLst), int(after)))
    prs.slides._sldIdLst.insert(index, sld_id)


def _final_spec_pages(deck):
    """Map each spec index to its final 1-based page after start-deck operations."""
    specs = slides_of(deck)
    meta = deck.get("meta", {}) if isinstance(deck, dict) else {}
    start_mode = bool(meta.get("starting_deck")) or any(
        spec.get("op") in {"keep", "edit", "replace", "insert", "delete"} for spec in specs)
    if not start_mode:
        pages, page = {}, 0
        for index, spec in enumerate(specs):
            if spec.get("op") == "delete":
                continue
            page += 1
            pages[index] = page
        return pages

    def integer(value, default):
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    original_count = 0
    for index, spec in enumerate(specs):
        op = spec.get("op", "edit")
        if op in {"keep", "edit", "replace", "delete"}:
            original_count = max(original_count, integer(spec.get("target"), index + 1))
        elif op in {"insert", "new"}:
            original_count = max(original_count, integer(spec.get("after"), 0))
    tokens = [("original", number) for number in range(1, max(0, original_count) + 1)]
    token_for_spec, inserted_after, deleted = {}, [], set()
    for index, spec in enumerate(specs):
        op = spec.get("op", "edit")
        target = integer(spec.get("target"), index + 1)
        if op in {"keep", "edit", "replace"}:
            token_for_spec[index] = ("original", target)
        elif op in {"insert", "new"}:
            after = integer(spec.get("after"), max(0, min(target, original_count)))
            after = max(0, min(after, original_count))
            position = after + sum(1 for previous in inserted_after if previous <= after)
            token = ("spec", index)
            tokens.insert(position, token)
            token_for_spec[index] = token
            inserted_after.append(after)
        elif op == "delete":
            deleted.add(target)
    tokens = [token for token in tokens
              if not (token[0] == "original" and token[1] in deleted)]
    by_token = {token: page for page, token in enumerate(tokens, 1)}
    return {index: by_token[token] for index, token in token_for_spec.items() if token in by_token}


def _expected_page_count(deck):
    meta = deck.get("meta", {}) if isinstance(deck, dict) else {}
    return meta.get("slide_count"), meta.get("max_pages")


def _check_page_count(prs, deck, report):
    exact, maximum = _expected_page_count(deck)
    n = len(prs.slides)
    report["slide_count"] = n
    if exact is not None and n != int(exact):
        report["problems"].append("最终页数 %d != 固定页数 %d" % (n, int(exact)))
    if maximum is not None and n > int(maximum):
        report["problems"].append("最终页数 %d 超上限 %d" % (n, int(maximum)))


def _new_report(deck, out_path):
    return {"ok": False, "engine": None, "out": out_path, "template_applied": False,
            "starting_deck_applied": False, "slide_count": 0, "slides_written": [],
            "images_inserted": 0, "tables_inserted": 0, "notes_written": 0,
            "problems": [], "warnings": [], "change_log": []}


def _build_with_pptx(deck, out_path, template, start_deck, ratio, notes, report):
    from pptx import Presentation
    from pptx.util import Inches
    meta = deck.get("meta", {}) if isinstance(deck, dict) else {}
    template = template or meta.get("template")
    start_deck = start_deck or meta.get("starting_deck")
    font = meta.get("font") or os.environ.get("PPT_FONT")
    base = start_deck or template
    inherit = bool(base)
    if base and not os.path.isfile(base):
        report["problems"].append("模板/起始 deck 不存在: %s" % base)
        base = None
        inherit = False
    if base:
        prs = Presentation(base)
        report["template_applied"] = bool(template and not start_deck)
        report["starting_deck_applied"] = bool(start_deck)
        report["base_sha256"] = sha256(base)
    else:
        prs = Presentation()
        prs.slide_width = Inches(13.333) if ratio == "16:9" else Inches(10)
        prs.slide_height = Inches(7.5)
        font = font or "Microsoft YaHei"

    specs = slides_of(deck)
    if start_deck:
        original = list(prs.slides)
        touched, deleted = set(), []
        inserted_after = []
        for i, spec in enumerate(specs):
            op = spec.get("op", "edit")
            target = int(spec.get("target", i + 1))
            sid = spec.get("id", "s%d" % (i + 1))
            if op in {"keep", "edit", "replace"}:
                if target < 1 or target > len(original):
                    report["problems"].append("%s: target %d 超出起始 deck 页数 %d" % (sid, target, len(original)))
                    continue
                if target in touched:
                    report["problems"].append("%s: target %d 被重复操作" % (sid, target))
                    continue
                touched.add(target)
                slide = original[target - 1]
                if op == "keep":
                    report["change_log"].append({"slide": sid, "op": "keep", "target": target})
                    continue
                if op == "replace":
                    _clear_for_replace(slide)
                _populate_slide(slide, spec, prs, True, font, report)
                report["change_log"].append({"slide": sid, "op": op, "target": target})
            elif op in {"insert", "new"}:
                slide = prs.slides.add_slide(_choose_layout(prs, spec))
                _populate_slide(slide, spec, prs, True, font, report)
                after = int(spec.get("after", target if 0 <= target <= len(original) else len(original)))
                if after < 0 or after > len(original):
                    report["problems"].append("%s: after %d 超出起始 deck 范围" % (sid, after))
                    after = max(0, min(after, len(original)))
                position = after + sum(1 for previous in inserted_after if previous < after)
                position += sum(1 for previous in inserted_after if previous == after)
                _move_last_slide(prs, position)
                inserted_after.append(after)
                report["change_log"].append({"slide": sid, "op": "insert", "after": after})
            elif op == "delete":
                if target < 1 or target > len(original):
                    report["problems"].append("%s: 删除目标越界 %d" % (sid, target))
                else:
                    deleted.append(target)
                    report["change_log"].append({"slide": sid, "op": "delete", "target": target})
            else:
                report["problems"].append("%s: 未知 op=%s" % (sid, op))
        for target in sorted(set(deleted), reverse=True):
            if target in touched:
                report["problems"].append("target %d 同时被编辑与删除" % target)
                continue
            _delete_slide(prs, original[target - 1])
    else:
        if template:
            _remove_all_slides(prs)
            report["change_log"].append({"op": "remove_template_example_slides"})
        for spec in specs:
            if spec.get("op") in {"keep", "delete"}:
                report["problems"].append("%s: 新建 deck 不支持 op=%s" % (spec.get("id"), spec.get("op")))
                continue
            slide = prs.slides.add_slide(_choose_layout(prs, spec))
            _populate_slide(slide, spec, prs, inherit, font, report)

    _check_page_count(prs, deck, report)
    if not notes:
        report["warnings"].append("按参数关闭备注；只有案例明确允许时才可交付")
    prs.save(out_path)
    report["engine"] = "python-pptx" + ("+start-deck" if start_deck else "+template" if template else "")
    report["out_sha256"] = sha256(out_path)
    return report


def _build_fallback(deck, out_path, ratio, notes, report, reason, template=None, start_deck=None):
    sys.path.insert(0, HERE)
    import ooxml
    meta = deck.get("meta", {}) if isinstance(deck, dict) else {}
    start_deck = start_deck or meta.get("starting_deck")
    template = template or meta.get("template")
    if start_deck:
        report["engine"] = "none"
        report["problems"].append("起始 deck 编辑需要 python-pptx；未生成会误删/误增页面的通用回退：%s" % reason)
        return report
    ooxml.build(deck, out_path, ratio=ratio, notes=notes)
    report["engine"] = "ooxml-fallback"
    required_base = template
    if required_base:
        report["problems"].append("python-pptx 主路径不可用，模板/起始 deck 未应用：%s" % reason)
    else:
        report["warnings"].append("使用无依赖 OOXML 回退：%s" % reason)
    report["slide_count"] = len(slides_of(deck))
    meta = deck.get("meta", {}) if isinstance(deck, dict) else {}
    if meta.get("slide_count") is not None and report["slide_count"] != int(meta["slide_count"]):
        report["problems"].append("最终页数 %d != 固定页数 %d" % (report["slide_count"], int(meta["slide_count"])))
    if meta.get("max_pages") is not None and report["slide_count"] > int(meta["max_pages"]):
        report["problems"].append("最终页数超上限")
    report["images_inserted"] = sum(len(_image_items(s)) for s in slides_of(deck))
    report["tables_inserted"] = sum(isinstance(s.get("table"), dict) for s in slides_of(deck))
    report["notes_written"] = sum(bool(_notes_text(s)) for s in slides_of(deck)) if notes else 0
    report["out_sha256"] = sha256(out_path)
    return report


def _validate_deck(deck, report):
    specs = slides_of(deck)
    ids = [s.get("id") for s in specs]
    if len(ids) != len(set(ids)):
        report["problems"].append("slide id 必须唯一")
    for spec in specs:
        sid = spec.get("id", "?")
        if spec.get("op") == "delete":
            continue
        if len(spec.get("bullets", []) or []) > 5:
            report["problems"].append("%s: bullets 超过5条" % sid)
        for item in _image_items(spec):
            path = item.get("path")
            if not path or not os.path.isfile(path) or os.path.getsize(path) == 0:
                report["problems"].append("%s: 图片缺失或为空: %s" % (sid, path))
            if item.get("needs_review") is True:
                report["problems"].append("%s: 候选图片尚未确认裁剪/图注，复核后将 needs_review=false: %s" % (sid, path))
        table = spec.get("table")
        if isinstance(table, dict):
            headers = table.get("headers", [])
            if not headers:
                report["problems"].append("%s: 表格缺 headers" % sid)
            for i, row in enumerate(table.get("rows", []), 1):
                if len(row) != len(headers):
                    report["problems"].append("%s: 表格第%d行列数不一致" % (sid, i))
        if spec.get("kind", "content") not in OPTIONAL_KINDS and spec.get("op") not in {"keep", "delete"}:
            if not (spec.get("bullets") or _image_items(spec) or spec.get("table")):
                report["warnings"].append("%s: 内容页仅有结论标题；若标题不足以支撑讲解，请补充 bullets/image/table" % sid)
            source = spec.get("source") if isinstance(spec.get("source"), dict) else {}
            if not source.get("locator"):
                report["problems"].append("%s: 内容页缺 source.locator" % sid)
            if not str(spec.get("notes", "")).strip():
                report["problems"].append("%s: 内容页缺少讲稿备注" % sid)


def build(deck, out_path, template=None, start_deck=None, ratio=None, notes=True):
    report = _new_report(deck, out_path)
    meta = deck.get("meta", {}) if isinstance(deck, dict) else {}
    ratio = ratio or meta.get("ratio") or "16:9"
    if not slides_of(deck):
        report["problems"].append("deck.slides 为空")
        return report
    _validate_deck(deck, report)
    if has_pptx():
        try:
            report = _build_with_pptx(deck, out_path, template, start_deck, ratio, notes, report)
        except Exception as e:  # noqa: BLE001
            report["problems"].append("python-pptx 构建失败：%s" % e)
    else:
        report = _build_fallback(deck, out_path, ratio, notes, report, "未安装 python-pptx",
                                 template=template, start_deck=start_deck)
    report["ok"] = not report["problems"] and os.path.isfile(out_path)
    return report


def _check_package(path):
    problems, notes = [], []
    rel_ns = "{http://schemas.openxmlformats.org/package/2006/relationships}"
    ct_ns = "{http://schemas.openxmlformats.org/package/2006/content-types}"
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            for name in names:
                if name.endswith((".xml", ".rels")):
                    ET.fromstring(z.read(name))
            ct = ET.fromstring(z.read("[Content_Types].xml"))
            overrides = {x.get("PartName", "").lstrip("/") for x in ct.findall(ct_ns + "Override")}
            slide_parts = sorted(n for n in names if n.startswith("ppt/slides/slide") and n.endswith(".xml"))
            for part in slide_parts:
                if part not in overrides:
                    problems.append("缺少 slide ContentType Override: %s" % part)
                rel_name = "ppt/slides/_rels/%s.rels" % posixpath.basename(part)
                if rel_name not in names:
                    problems.append("缺少 slide relationships: %s" % rel_name)
                    continue
                rels = ET.fromstring(z.read(rel_name))
                if not any((r.get("Type") or "").endswith("/slideLayout") for r in rels):
                    problems.append("slide 未关联 slideLayout: %s" % part)
                root = ET.fromstring(z.read(part))
                ids = [x.get("id") for x in root.iter() if x.tag.endswith("}cNvPr")]
                if len(ids) != len(set(ids)):
                    problems.append("slide 形状 id 重复: %s" % part)
            for rel_name in [n for n in names if n.endswith(".rels")]:
                base = "" if rel_name == "_rels/.rels" else rel_name.split("/_rels/")[0]
                for rel in ET.fromstring(z.read(rel_name)).findall(rel_ns + "Relationship"):
                    if rel.get("TargetMode") == "External":
                        continue
                    target = rel.get("Target") or ""
                    if target.startswith(("http:", "https:", "mailto:")):
                        continue
                    resolved = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join(base, target))
                    if resolved not in names:
                        problems.append("关系目标不存在: %s -> %s" % (rel_name, resolved))
            notes.append("package_parts=%d slides=%d" % (len(names), len(slide_parts)))
    except Exception as e:  # noqa: BLE001
        problems.append("PPTX 包校验失败: %s" % e)
    return problems, notes


def check(out_path, deck=None):
    problems, notes = _check_package(out_path)
    if not os.path.isfile(out_path):
        return ["文件不存在: %s" % out_path], notes
    if has_pptx():
        try:
            from pptx import Presentation
            prs = Presentation(out_path)
            notes.append("slides=%d" % len(prs.slides))
            if deck is not None:
                exact, maximum = _expected_page_count(deck)
                if exact is not None and len(prs.slides) != int(exact):
                    problems.append("重开后页数 %d != %d" % (len(prs.slides), int(exact)))
                if maximum is not None and len(prs.slides) > int(maximum):
                    problems.append("重开后页数超上限")
                specs = slides_of(deck)
                final_pages = _final_spec_pages(deck)
                for i, spec in enumerate(specs):
                    if spec.get("op") == "delete":
                        continue
                    page = final_pages.get(i)
                    if page is None or page > len(prs.slides):
                        problems.append("deck spec %s 无法映射到重开后的页面" % spec.get("id", i + 1))
                        continue
                    slide = prs.slides[page - 1]
                    if spec.get("op") == "keep":
                        continue
                    title_shape = slide.shapes.title
                    if title_shape is None:
                        title_shape = next((s for s in slide.shapes
                                            if s.name in {"Title", "Title 1"} and getattr(s, "has_text_frame", False)), None)
                    title = title_shape.text.strip() if title_shape is not None else ""
                    if spec.get("title") and title != str(spec["title"]).strip():
                        problems.append("slide %d 标题与 deck spec 不一致" % page)
                    expected_images = len(_image_items(spec))
                    actual_images = sum(1 for s in slide.shapes if s.shape_type == 13)
                    if actual_images < expected_images:
                        problems.append("slide %d 图片 %d < 预期 %d" % (page, actual_images, expected_images))
                    if spec.get("table") and not any(getattr(s, "has_table", False) for s in slide.shapes):
                        problems.append("slide %d 缺少原生表格" % page)
                    if spec.get("kind", "content") not in OPTIONAL_KINDS:
                        text = slide.notes_slide.notes_text_frame.text.strip() if slide.has_notes_slide else ""
                        if not text:
                            problems.append("slide %d 无有效讲稿备注" % page)
                        source = spec.get("source") if isinstance(spec.get("source"), dict) else {}
                        if source.get("locator") and source["locator"] not in text:
                            problems.append("slide %d 备注缺证据定位符" % page)
            for i, slide in enumerate(prs.slides):
                for shape in slide.shapes:
                    relevant = getattr(shape, "has_text_frame", False) or getattr(shape, "has_table", False) or shape.shape_type == 13
                    if not relevant:
                        continue
                    tol = int(prs.slide_width * 0.01)
                    if shape.left < -tol or shape.top < -tol or shape.left + shape.width > prs.slide_width + tol or shape.top + shape.height > prs.slide_height + tol:
                        problems.append("slide %d 形状越界: %s" % (i + 1, shape.name))
        except Exception as e:  # noqa: BLE001
            problems.append("python-pptx 重开失败: %s" % e)
    return problems, notes


def evidence(deck):
    content_map, quotes = [], []
    final_pages = _final_spec_pages(deck)
    for i, spec in enumerate(slides_of(deck)):
        if spec.get("op") == "delete":
            continue
        source = spec.get("source") if isinstance(spec.get("source"), dict) else {}
        page = final_pages.get(i, i + 1)
        claims = spec.get("claims") if isinstance(spec.get("claims"), list) else None
        if not claims:
            claims = [{"text": spec.get("title", ""), "locator": source.get("locator"),
                       "quote": source.get("quote"), "page": source.get("page")}]
        for j, claim in enumerate(claims):
            item = {"slide": spec.get("id", "s%d" % (i + 1)), "page": page,
                    "claim": claim.get("text") or claim.get("claim") or spec.get("title", "")}
            loc = claim.get("locator") or source.get("locator")
            quote = claim.get("quote") or source.get("quote")
            if loc:
                item["locator"] = loc
            if quote:
                item["quote"] = quote
                quotes.append({"id": "%s-q%d" % (item["slide"], j + 1),
                               "quote": quote, "locator": loc})
            if claim.get("page") or source.get("page"):
                item["source_page"] = claim.get("page") or source.get("page")
            if spec.get("uncertainty"):
                item["uncertainty"] = spec["uncertainty"]
            content_map.append(item)
        for asset in _image_items(spec):
            mapped = {"slide": spec.get("id", "s%d" % (i + 1)), "page": page,
                      "element": "image", "claim": asset.get("caption") or spec.get("title", ""),
                      "asset_path": asset.get("path"), "kind": asset.get("kind"),
                      "needs_review": bool(asset.get("needs_review", False))}
            locator = asset.get("locator") or source.get("locator")
            if locator:
                mapped["locator"] = locator
            if asset.get("source_page") or source.get("page"):
                mapped["source_page"] = asset.get("source_page") or source.get("page")
            if asset.get("crop_box") or asset.get("bbox"):
                mapped["crop_box"] = asset.get("crop_box") or asset.get("bbox")
            content_map.append(mapped)
        if isinstance(spec.get("table"), dict):
            mapped = {"slide": spec.get("id", "s%d" % (i + 1)), "page": page,
                      "element": "native_table", "claim": spec.get("title", ""),
                      "rows": len(spec["table"].get("rows", []) or [])}
            if source.get("locator"):
                mapped["locator"] = source["locator"]
            content_map.append(mapped)
    return content_map, quotes


def inspect(path):
    if not has_pptx():
        return {"problems": ["inspect 需要 python-pptx"], "path": path}
    from pptx import Presentation
    prs = Presentation(path)
    return {"path": path, "sha256": sha256(path), "slide_width": prs.slide_width,
            "slide_height": prs.slide_height, "slide_count": len(prs.slides),
            "layouts": [{"index": i, "name": x.name,
                         "placeholders": [{"idx": p.placeholder_format.idx,
                                           "type": _ph_type(p), "name": p.name,
                                           "left": p.left, "top": p.top,
                                           "width": p.width, "height": p.height}
                                          for p in x.placeholders]}
                        for i, x in enumerate(_all_layouts(prs))],
            "slides": [{"page": i + 1, "slide_id": s.slide_id, "layout": s.slide_layout.name,
                        "title": s.shapes.title.text if s.shapes.title is not None else "",
                        "has_notes": s.has_notes_slide}
                       for i, s in enumerate(prs.slides)], "problems": []}


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    ins = sub.add_parser("inspect")
    ins.add_argument("pptx")
    ins.set_defaults(fn=do_inspect)
    b = sub.add_parser("build")
    b.add_argument("deck")
    b.add_argument("-o", "--out", required=True)
    b.add_argument("--template", default=None)
    b.add_argument("--start-deck", default=None)
    b.add_argument("--ratio", default=None, choices=["16:9", "4:3"])
    b.add_argument("--notes", action="store_true", help="兼容旧命令；备注默认开启")
    b.add_argument("--no-notes", action="store_true")
    b.add_argument("--check", action="store_true")
    b.add_argument("--report", default=None)
    b.set_defaults(fn=do_build)
    c = sub.add_parser("check")
    c.add_argument("pptx")
    c.add_argument("--deck", default=None)
    c.add_argument("--json", action="store_true")
    c.set_defaults(fn=do_check)
    e = sub.add_parser("evidence")
    e.add_argument("deck")
    e.add_argument("--map-out", default=None)
    e.add_argument("--quotes-out", default=None)
    e.set_defaults(fn=do_evidence)
    args = ap.parse_args()
    args.fn(args)


def do_inspect(args):
    print(json.dumps(inspect(args.pptx), ensure_ascii=False, indent=2))


def do_build(args):
    deck = load_json(args.deck)
    report = build(deck, args.out, template=args.template, start_deck=args.start_deck,
                   ratio=args.ratio, notes=not args.no_notes)
    if args.check and os.path.isfile(args.out):
        problems, notes = check(args.out, deck)
        report["problems"].extend(problems)
        report["check_notes"] = notes
        report["ok"] = not report["problems"]
    if args.report:
        with open(args.report, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    sys.exit(0 if report["ok"] else 1)


def do_check(args):
    deck = load_json(args.deck) if args.deck else None
    problems, notes = check(args.pptx, deck)
    out = {"problems": problems, "notes": notes, "ok": not problems}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    sys.exit(1 if problems else 0)


def do_evidence(args):
    content_map, quotes = evidence(load_json(args.deck))
    if args.map_out:
        with open(args.map_out, "w", encoding="utf-8") as f:
            json.dump(content_map, f, ensure_ascii=False, indent=2)
    if args.quotes_out:
        with open(args.quotes_out, "w", encoding="utf-8") as f:
            json.dump(quotes, f, ensure_ascii=False, indent=2)
    print(json.dumps({"content_map": content_map, "quotes": quotes}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
