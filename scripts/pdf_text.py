#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PDF 抽取：文本块（带 p<页>b<块> 定位符）与图片清单。

用法:
  pdf_text.py extract <pdf> -o blocks.json [--text paper.txt] [--pages 1-5,7]
  pdf_text.py images  <pdf> -o images.json

后端优先级：pymupdf(fitz) > pdftotext(pdftoppm 同包) > pdfplumber > pypdf。
纯标准库兜底：只有 pypdf/pdftotext 都没有时才失败，并给出可读报错。
"""
import argparse
import json
import os
import subprocess
import sys


def has_pymupdf():
    try:
        import fitz  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def extract_pymupdf(path, pages):
    import fitz
    doc = fitz.open(path)
    blocks = []
    text_all = []
    page_iter = pages if pages else range(len(doc))
    for pno in page_iter:
        pno = int(pno)
        if pno < 0 or pno >= len(doc):
            continue
        page = doc.load_page(pno)
        raw = page.get_text("blocks")
        bi = 0
        page_text = []
        for x0, y0, x1, y1, text, block_no, block_type in raw:
            t = (text or "").strip()
            if not t:
                continue
            blocks.append({
                "locator": "p%db%d" % (pno + 1, bi),
                "page": pno + 1,
                "block": bi,
                "text": t,
                "bbox": [round(float(x0), 1), round(float(y0), 1),
                         round(float(x1), 1), round(float(y1), 1)],
                "type": int(block_type),
            })
            page_text.append(t)
            bi += 1
        text_all.append({"page": pno + 1, "text": "\n".join(page_text)})
    doc.close()
    return blocks, text_all


def _pdftotext_pages(path, pages):
    """返回 {page: text}，用 pdftotext -f/-l 分段调用。"""
    out = {}
    if pages:
        for p in pages:
            try:
                r = subprocess.run(
                    ["pdftotext", "-f", str(p), "-l", str(p), "-layout", path, "-"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                    timeout=120)
                if r.returncode == 0:
                    out[int(p)] = r.stdout
            except Exception:  # noqa: BLE001
                pass
    else:
        try:
            r = subprocess.run(["pdftotext", "-layout", path, "-"],
                               capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=300)
            if r.returncode == 0:
                pages_text = r.stdout.split("\f")
                for i, t in enumerate(pages_text):
                    out[i + 1] = t
        except Exception:  # noqa: BLE001
            pass
    return out


def extract_pdftotext(path, pages):
    page_map = _pdftotext_pages(path, pages)
    blocks, text_all = [], []
    for pno in sorted(page_map):
        txt = page_map[pno]
        # 用空行切段作为“块”
        paras = [p.strip() for p in txt.split("\n\n") if p.strip()]
        if not paras:
            # 逐行兜底
            paras = [ln.strip() for ln in txt.splitlines() if ln.strip()]
        for bi, para in enumerate(paras):
            blocks.append({"locator": "p%db%d" % (pno, bi),
                           "page": pno, "block": bi, "text": para})
        text_all.append({"page": pno, "text": txt})
    return blocks, text_all


def extract_pdfplumber(path, pages):
    import pdfplumber
    blocks, text_all = [], []
    with pdfplumber.open(path) as pdf:
        page_iter = [int(p) - 1 for p in pages] if pages else range(len(pdf.pages))
        for pno in page_iter:
            if pno < 0 or pno >= len(pdf.pages):
                continue
            page = pdf.pages[pno]
            txt = page.extract_text() or ""
            paras = [p.strip() for p in txt.split("\n\n") if p.strip()]
            for bi, para in enumerate(paras):
                blocks.append({"locator": "p%db%d" % (pno + 1, bi),
                               "page": pno + 1, "block": bi, "text": para})
            text_all.append({"page": pno + 1, "text": txt})
    return blocks, text_all


def extract_pypdf(path, pages):
    from pypdf import PdfReader
    reader = PdfReader(path)
    blocks, text_all = [], []
    for pno in range(len(reader.pages)):
        if pages and (pno + 1) not in [int(p) for p in pages]:
            continue
        txt = (reader.pages[pno].extract_text() or "")
        paras = [p.strip() for p in txt.split("\n\n") if p.strip()]
        for bi, para in enumerate(paras):
            blocks.append({"locator": "p%db%d" % (pno + 1, bi),
                           "page": pno + 1, "block": bi, "text": para})
        text_all.append({"page": pno + 1, "text": txt})
    return blocks, text_all


def extract(path, pages):
    if has_pymupdf():
        engine = "pymupdf"
        blocks, text_all = extract_pymupdf(path, pages)
    else:
        page_map = _pdftotext_pages(path, pages)
        if page_map:
            engine = "pdftotext"
            blocks, text_all = extract_pdftotext(path, pages)
        else:
            try:
                import pdfplumber  # noqa: F401
                engine = "pdfplumber"
                blocks, text_all = extract_pdfplumber(path, pages)
            except Exception:  # noqa: BLE001
                engine = "pypdf"
                blocks, text_all = extract_pypdf(path, pages)
    return engine, blocks, text_all


def list_images(path):
    images = []
    if has_pymupdf():
        import fitz
        doc = fitz.open(path)
        for pno in range(len(doc)):
            page = doc.load_page(pno)
            for img in page.get_images(full=True):
                xref = img[0]
                try:
                    pix = fitz.Pixmap(doc, xref)
                    images.append({"page": pno + 1, "xref": xref,
                                   "width": pix.width, "height": pix.height,
                                   "colorspace": pix.colorspace.name if pix.colorspace else None,
                                   "smask": img[1]})
                    pix = None
                except Exception:  # noqa: BLE001
                    images.append({"page": pno + 1, "xref": xref})
        doc.close()
    else:
        try:
            r = subprocess.run(["pdfimages", "-list", path],
                               capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=120)
            if r.returncode == 0:
                for line in r.stdout.splitlines()[2:]:
                    parts = line.split()
                    if len(parts) >= 2 and parts[0].isdigit():
                        images.append({"page": int(parts[0]), "raw": line.strip()})
        except Exception:  # noqa: BLE001
            pass
    return images


def find_figure_captions(path, pages=None):
    """定位图/表注：返回 [{page, bbox, text, kind}]，kind 为 figure/table。"""
    import re
    caps = []
    if not has_pymupdf():
        return caps
    import fitz
    doc = fitz.open(path)
    fig_re = re.compile(r"^\s*(图\s*\d+|Fig(?:ure)?\.?\s*\d+)\b", re.I)
    tab_re = re.compile(r"^\s*(表\s*\d+|Table\.?\s*\d+)\b", re.I)
    page_iter = [int(p) - 1 for p in pages] if pages else range(len(doc))
    for pno in page_iter:
        if pno < 0 or pno >= len(doc):
            continue
        page = doc.load_page(pno)
        for x0, y0, x1, y1, text, bno, btype in page.get_text("blocks"):
            t = (text or "").strip()
            if len(t) > 200:
                continue
            if fig_re.match(t):
                kind = "figure"
            elif tab_re.match(t):
                kind = "table"
            else:
                continue
            caps.append({"page": pno + 1, "bbox": [round(float(x0), 1), round(float(y0), 1),
                                                   round(float(x1), 1), round(float(y1), 1)],
                         "text": t[:200], "kind": kind})
    doc.close()
    return caps


def extract_figures(path, outdir, dpi=200, pages=None, max_dim=3000):
    """提取图表素材：内嵌位图 + 整页渲染 + 图注定位。

    返回 {"embedded": [...], "pages": [...], "captions": [...], "outdir": outdir}。
    """
    os.makedirs(outdir, exist_ok=True)
    embedded, rendered = [], []
    if has_pymupdf():
        import fitz
        doc = fitz.open(path)
        page_iter = [int(p) - 1 for p in pages] if pages else range(len(doc))
        for pno in page_iter:
            if pno < 0 or pno >= len(doc):
                continue
            page = doc.load_page(pno)
            # 1) 内嵌位图
            for img in page.get_images(full=True):
                xref = img[0]
                try:
                    pix = fitz.Pixmap(doc, xref)
                    if pix.n > 4:
                        pix = fitz.Pixmap(fitz.csRGB, pix)
                    fn = os.path.join(outdir, "p%02d_img%03d.png" % (pno + 1, xref))
                    if max(pix.width, pix.height) > max_dim:
                        zoom = max_dim / max(pix.width, pix.height)
                        pix = fitz.Pixmap(pix, int(pix.width * zoom), int(pix.height * zoom))
                    pix.save(fn)
                    embedded.append({"page": pno + 1, "xref": xref, "file": fn,
                                     "width": pix.width, "height": pix.height})
                    pix = None
                except Exception:  # noqa: BLE001
                    pass
            # 2) 整页渲染（供裁取矢量图/整图）
            zoom = dpi / 72.0
            mat = fitz.Matrix(zoom, zoom)
            pix = page.get_pixmap(matrix=mat, alpha=False)
            if max(pix.width, pix.height) > max_dim:
                z2 = max_dim / max(pix.width, pix.height)
                pix = page.get_pixmap(matrix=fitz.Matrix(zoom * z2, zoom * z2), alpha=False)
            fn = os.path.join(outdir, "p%02d_page.png" % (pno + 1))
            pix.save(fn)
            rendered.append({"page": pno + 1, "file": fn,
                             "width": pix.width, "height": pix.height, "dpi": round(zoom * 72)})
        doc.close()
    else:
        # 无 pymupdf：pdftoppm 整页渲染，pdfimages 提位图
        if subprocess.run(["pdftoppm", "-r", str(dpi), "-png", path,
                           os.path.join(outdir, "page")], capture_output=True).returncode == 0:
            for f in sorted(os.listdir(outdir)):
                if f.startswith("page"):
                    rendered.append({"file": os.path.join(outdir, f)})
        try:
            subprocess.run(["pdfimages", "-png", path, os.path.join(outdir, "img")],
                           capture_output=True, timeout=300)
            for f in sorted(os.listdir(outdir)):
                if f.startswith("img") and f.lower().endswith(".png"):
                    embedded.append({"file": os.path.join(outdir, f)})
        except Exception:  # noqa: BLE001
            pass
    captions = find_figure_captions(path, pages)
    return {"embedded": embedded, "pages": rendered, "captions": captions, "outdir": outdir}


def parse_pages(s):
    if not s:
        return None
    out = []
    for part in s.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            out.extend(range(int(a), int(b) + 1))
        else:
            out.append(int(part))
    return out


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("extract")
    e.add_argument("pdf")
    e.add_argument("-o", "--out", required=True)
    e.add_argument("--text", default=None)
    e.add_argument("--pages", default=None)
    e.set_defaults(fn=do_extract)
    i = sub.add_parser("images")
    i.add_argument("pdf")
    i.add_argument("-o", "--out", required=True)
    i.set_defaults(fn=do_images)
    fg = sub.add_parser("figures")
    fg.add_argument("pdf")
    fg.add_argument("-o", "--out", required=True)
    fg.add_argument("--dpi", type=int, default=200)
    fg.add_argument("--pages", default=None)
    fg.set_defaults(fn=do_figures)
    args = ap.parse_args()
    args.fn(args)


def do_extract(args):
    if not os.path.isfile(args.pdf):
        print(json.dumps({"error": "no such file: %s" % args.pdf}), file=sys.stderr)
        sys.exit(1)
    pages = parse_pages(args.pages)
    engine, blocks, text_all = extract(args.pdf, pages)
    out = {"engine": engine, "pages": len(text_all), "blocks": blocks}
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    if args.text:
        with open(args.text, "w", encoding="utf-8") as f:
            for p in text_all:
                f.write("\f\n===== PAGE %s =====\n" % p["page"])
                f.write(p["text"])
                f.write("\n")
    print(json.dumps({"engine": engine, "pages": len(text_all),
                      "blocks": len(blocks), "out": args.out}))


def do_images(args):
    if not os.path.isfile(args.pdf):
        print(json.dumps({"error": "no such file: %s" % args.pdf}), file=sys.stderr)
        sys.exit(1)
    images = list_images(args.pdf)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump({"images": images}, f, ensure_ascii=False, indent=1)
    print(json.dumps({"images": len(images), "out": args.out}))


def do_figures(args):
    if not os.path.isfile(args.pdf):
        print(json.dumps({"error": "no such file: %s" % args.pdf}), file=sys.stderr)
        sys.exit(1)
    pages = parse_pages(args.pages)
    result = extract_figures(args.pdf, args.out, dpi=args.dpi, pages=pages)
    with open(os.path.join(args.out, "figures.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    print(json.dumps({"embedded": len(result["embedded"]),
                      "pages": len(result["pages"]),
                      "captions": len(result["captions"]),
                      "outdir": args.out}, ensure_ascii=False))


if __name__ == "__main__":
    main()
