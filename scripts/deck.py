#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""deck.json → 可编辑 .pptx。

用法:
  deck.py build <deck.json> -o out.pptx [--template t.pptx] [--notes] [--ratio 16:9] [--check]
  deck.py check <out.pptx> [--json]

生成策略：
  1) 有 python-pptx：标准生成；给 --template 时基于模板复制并填占位符。
  2) 无 python-pptx：调用 ooxml.py 无依赖回退（无法复用模板母版时会在输出里说明）。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def has_pptx():
    try:
        import pptx  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _set_run_font(run, name):
    """同时设置 latin 与东亚(ea)字体，避免中文回退导致换机渲染崩版。"""
    from pptx.oxml.ns import qn
    run.font.name = name
    rPr = run._r.get_or_add_rPr()
    ea = rPr.find(qn("a:ea"))
    if ea is None:
        ea = rPr.makeelement(qn("a:ea"), {})
        rPr.append(ea)
    ea.set("typeface", name)


def _build_with_pptx(deck, out_path, template, ratio, notes):
    from pptx import Presentation
    from pptx.util import Inches, Pt
    from pptx.dml.color import RGBColor

    meta = deck.get("meta", {}) if isinstance(deck, dict) else {}
    font_name = meta.get("font") or os.environ.get("PPT_FONT") or "Microsoft YaHei"

    if template and os.path.isfile(template):
        prs = Presentation(template)
        use_template = True
    else:
        prs = Presentation()
        prs.slide_width = Inches(13.333) if ratio == "16:9" else Inches(10)
        prs.slide_height = Inches(7.5)
        use_template = False

    blank = None
    for layout in prs.slide_masters[0].slide_layouts:
        if getattr(layout, "name", "").lower() in ("blank", "空白"):
            blank = layout
            break
    if blank is None:
        blank = prs.slide_masters[0].slide_layouts[6] if len(prs.slide_masters[0].slide_layouts) > 6 \
            else prs.slide_masters[0].slide_layouts[-1]

    slides = deck.get("slides", []) if isinstance(deck, dict) else deck
    for slide in slides:
        s = prs.slides.add_slide(blank)
        kind = slide.get("kind", "content")
        title = slide.get("title", "")
        bullets = slide.get("bullets", []) or []
        image = slide.get("image")
        notes_text = slide.get("notes", "")

        def _fill_title(tb):
            tb.text = title
            for p in tb.paragraphs:
                for r in p.runs:
                    r.font.size = Pt(28 if kind != "title" else 40)
                    r.font.bold = True
                    r.font.color.rgb = RGBColor(0x1F, 0x38, 0x64)
                    _set_run_font(r, font_name)
            return True

        title_done = False
        if use_template:
            for ph in s.placeholders:
                pf = ph.placeholder_format
                if pf.type is not None and str(pf.type).endswith("TITLE") and pf.idx == 0:
                    _fill_title(ph)
                    title_done = True
                    break
            for ph in s.placeholders:
                pf = ph.placeholder_format
                if not title_done and pf.type is not None and str(pf.type).endswith("TITLE"):
                    _fill_title(ph)
                    title_done = True
                    break

        if not title_done:
            tb = s.shapes.add_textbox(Inches(0.5), Inches(0.25),
                                      Inches(12.3), Inches(1.0))
            tf = tb.text_frame
            tf.text = title
            for p in tf.paragraphs:
                for r in p.runs:
                    r.font.size = Pt(28 if kind != "title" else 40)
                    r.font.bold = True
                    r.font.color.rgb = RGBColor(0x1F, 0x38, 0x64)
                    _set_run_font(r, font_name)

        if kind != "title" and bullets:
            top = Inches(1.4)
            body_box = s.shapes.add_textbox(Inches(0.5), top, Inches(12.3), Inches(3.5))
            tf = body_box.text_frame
            tf.word_wrap = True
            for i, b in enumerate(bullets):
                p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
                p.text = b
                p.level = 0
                for r in p.runs:
                    r.font.size = Pt(18)
                    _set_run_font(r, font_name)

        if image and isinstance(image, dict) and image.get("path") and os.path.isfile(image["path"]):
            try:
                s.shapes.add_picture(image["path"], Inches(0.5), Inches(5.0), height=Inches(2.2))
            except Exception:  # noqa: BLE001
                pass

        if notes and notes_text:
            s.notes_slide.notes_text_frame.text = notes_text

    prs.save(out_path)
    return "python-pptx" + ("+template" if use_template else "")


def _build_fallback(deck, out_path, ratio, notes):
    sys.path.insert(0, HERE)
    import ooxml
    ooxml.build(deck, out_path, ratio=ratio, notes=notes)
    return "ooxml-fallback"


def build(deck, out_path, template=None, ratio="16:9", notes=True):
    engine = None
    if has_pptx():
        try:
            engine = _build_with_pptx(deck, out_path, template, ratio, notes)
        except Exception as e:  # noqa: BLE001
            engine = _build_fallback(deck, out_path, ratio, notes)
            engine = "%s (python-pptx 失败: %s)" % (engine, e)
    else:
        engine = _build_fallback(deck, out_path, ratio, notes)
    return engine, out_path


def check(out_path):
    """重开并验证可编辑性。有 python-pptx 用其重开，否则校验 zip 与 XML 良构。"""
    problems, notes = [], []
    if not os.path.isfile(out_path):
        return ["文件不存在"], ["无法检查"]
    if has_pptx():
        try:
            from pptx import Presentation
            prs = Presentation(out_path)
            notes.append("slides=%d" % len(prs.slides))
            for i, s in enumerate(prs.slides):
                if s.has_notes_slide:
                    notes.append("slide%d: notes 存在" % (i + 1))
        except Exception as e:  # noqa: BLE001
            problems.append("python-pptx 打不开: %s" % e)
    else:
        import zipfile
        from xml.etree import ElementTree as ET
        try:
            with zipfile.ZipFile(out_path) as z:
                names = z.namelist()
                for n in names:
                    if n.endswith(".xml") or n.endswith(".rels"):
                        ET.fromstring(z.read(n))
                notes.append("zip 校验通过，parts=%d" % len(names))
        except Exception as e:  # noqa: BLE001
            problems.append("zip/XML 校验失败: %s" % e)
    return problems, notes


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("deck")
    b.add_argument("-o", "--out", required=True)
    b.add_argument("--template", default=None)
    b.add_argument("--ratio", default="16:9", choices=["16:9", "4:3"])
    b.add_argument("--notes", action="store_true")
    b.add_argument("--check", action="store_true")
    b.set_defaults(fn=do_build)
    c = sub.add_parser("check")
    c.add_argument("pptx")
    c.add_argument("--json", action="store_true")
    c.set_defaults(fn=do_check)
    args = ap.parse_args()
    args.fn(args)


def do_build(args):
    with open(args.deck, "r", encoding="utf-8") as f:
        deck = json.load(f)
    engine, out = build(deck, args.out, template=args.template,
                        ratio=args.ratio, notes=args.notes)
    result = {"engine": engine, "out": out}
    if args.check:
        problems, notes = check(out)
        result["problems"] = problems
        result["notes"] = notes
    print(json.dumps(result, ensure_ascii=False, indent=2))


def do_check(args):
    problems, notes = check(args.pptx)
    out = {"problems": problems, "notes": notes, "ok": not problems}
    print(json.dumps(out, ensure_ascii=False, indent=2) if args.json
          else "OK" if not problems else "PROBLEMS: %s" % problems)
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
