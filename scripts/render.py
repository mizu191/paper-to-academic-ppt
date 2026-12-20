#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""渲染预览：office→PDF→PNG，或从 deck.json 直接出 SVG 兜底。

用法:
  render.py office <pptx> -o outdir [--png] [--pdf] [--dpi 150]
  render.py preview <deck.json> -o outdir [--png] [--dpi 150]
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
from xml.sax.saxutils import escape


def _which(cmd):
    return shutil.which(cmd)


def office(pptx, outdir, want_png=True, want_pdf=True, dpi=150):
    os.makedirs(outdir, exist_ok=True)
    report = {"engine": None, "files": [], "problems": []}
    soffice = _which("soffice") or _which("libreoffice")
    if not soffice:
        report["problems"].append("no soffice/libreoffice")
        return report
    try:
        r = subprocess.run([soffice, "--headless", "--convert-to", "pdf",
                            "--outdir", outdir, pptx],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=300)
    except Exception as e:  # noqa: BLE001
        report["problems"].append("soffice 失败: %s" % e)
        return report
    base = os.path.splitext(os.path.basename(pptx))[0]
    pdf = os.path.join(outdir, base + ".pdf")
    if not os.path.isfile(pdf):
        # LibreOffice 可能输出到别处，找一下
        cand = [f for f in os.listdir(outdir) if f.lower().endswith(".pdf")]
        pdf = os.path.join(outdir, cand[0]) if cand else None
        if not pdf:
            report["problems"].append("soffice 未产出 pdf: %s" % (r.stdout + r.stderr)[:300])
            return report
    report["engine"] = "soffice"
    if want_pdf:
        report["files"].append(pdf)
    if want_png:
        pngs = _pdf_to_png(pdf, outdir, dpi)
        report["files"].extend(pngs)
        if not pngs:
            report["problems"].append("pdftoppm/mutool 不可用，无法出 PNG")
    return report


def _pdf_to_png(pdf, outdir, dpi):
    pngs = []
    base = os.path.splitext(os.path.basename(pdf))[0]
    if _which("pdftoppm"):
        prefix = os.path.join(outdir, base)
        subprocess.run(["pdftoppm", "-r", str(dpi), "-png", pdf, prefix],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=300)
        pngs = [os.path.join(outdir, f) for f in os.listdir(outdir)
                if f.startswith(base) and f.lower().endswith(".png")]
    elif _which("mutool"):
        subprocess.run(["mutool", "draw", "-r", str(dpi), "-o",
                        os.path.join(outdir, base + "-%d.png"), pdf],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=300)
        pngs = [os.path.join(outdir, f) for f in os.listdir(outdir)
                if f.lower().endswith(".png")]
    return sorted(pngs)


def _svg_slide(i, slide, sw=1280, sh=720):
    kind = slide.get("kind", "content")
    title = slide.get("title", "")
    bullets = slide.get("bullets", []) or []
    if kind == "title":
        items = ['<text x="%d" y="%d" text-anchor="middle" font-size="56" '
                 'font-weight="bold" fill="#1F3864" font-family="Microsoft YaHei, sans-serif">%s</text>'
                 % (sw // 2, sh // 2 - 40, escape(title))]
        sub = slide.get("subtitle", "")
        if sub:
            items.append('<text x="%d" y="%d" text-anchor="middle" font-size="28" '
                         'fill="#595959" font-family="Microsoft YaHei, sans-serif">%s</text>'
                         % (sw // 2, sh // 2 + 30, escape(sub)))
    else:
        items = ['<text x="60" y="80" font-size="40" font-weight="bold" '
                 'fill="#1F3864" font-family="Microsoft YaHei, sans-serif">%s</text>'
                 % escape(title)]
        y = 150
        for b in bullets:
            items.append('<text x="80" y="%d" font-size="26" fill="#222222" '
                         'font-family="Microsoft YaHei, sans-serif">&#8226; %s</text>'
                         % (y, escape(b)))
            y += 44
        img = slide.get("image")
        if isinstance(img, dict) and img.get("path"):
            items.append('<text x="80" y="%d" font-size="18" fill="#888888">[图: %s]</text>'
                         % (y + 10, escape(os.path.basename(img["path"]))))
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
            'viewBox="0 0 %d %d"><rect width="100%%" height="100%%" fill="#FFFFFF"/>'
            '%s</svg>' % (sw, sh, sw, sh, "".join(items)))


def preview(deck_path, outdir, want_png=True, dpi=150):
    os.makedirs(outdir, exist_ok=True)
    with open(deck_path, "r", encoding="utf-8") as f:
        deck = json.load(f)
    slides = deck.get("slides", []) if isinstance(deck, dict) else deck
    report = {"engine": "svg", "files": [], "problems": []}
    for i, slide in enumerate(slides):
        svg = _svg_slide(i, slide)
        svg_path = os.path.join(outdir, "slide%02d.svg" % (i + 1))
        with open(svg_path, "w", encoding="utf-8") as f:
            f.write(svg)
        report["files"].append(svg_path)
    if want_png:
        rsvg = _which("rsvg-convert") or _which("inkscape")
        cairo = False
        if rsvg:
            for svg in report["files"]:
                png = svg[:-4] + ".png"
                subprocess.run([rsvg, "-w", "1280", "-h", "720", "-o", png, svg],
                               capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=120)
                if os.path.isfile(png):
                    report["files"].append(png)
        else:
            try:
                import cairosvg  # noqa: F401
                cairo = True
            except Exception:  # noqa: BLE001
                cairo = False
            if cairo:
                for svg in report["files"]:
                    png = svg[:-4] + ".png"
                    import cairosvg as cs
                    cs.svg2png(url=svg, write_to=png, output_width=1280, output_height=720)
                    report["files"].append(png)
            else:
                report["problems"].append("无 rsvg-convert/inkscape/cairosvg，仅产出 SVG 矢量预览")
    return report


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    o = sub.add_parser("office")
    o.add_argument("pptx")
    o.add_argument("-o", "--out", required=True)
    o.add_argument("--png", action="store_true")
    o.add_argument("--pdf", action="store_true")
    o.add_argument("--dpi", type=int, default=150)
    o.set_defaults(fn=do_office)
    p = sub.add_parser("preview")
    p.add_argument("deck")
    p.add_argument("-o", "--out", required=True)
    p.add_argument("--png", action="store_true")
    p.add_argument("--dpi", type=int, default=150)
    p.set_defaults(fn=do_preview)
    args = ap.parse_args()
    args.fn(args)


def do_office(args):
    report = office(args.pptx, args.out, want_png=args.png or not args.pdf,
                    want_pdf=args.pdf or True, dpi=args.dpi)
    print(json.dumps(report, ensure_ascii=False, indent=2))


def do_preview(args):
    report = preview(args.deck, args.out, want_png=args.png, dpi=args.dpi)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
