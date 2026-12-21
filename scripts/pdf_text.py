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
    page_iter = [int(p) - 1 for p in pages] if pages else range(len(doc))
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
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
                if r.returncode == 0:
                    out[int(p)] = r.stdout
            except Exception:  # noqa: BLE001
                pass
    else:
        try:
            r = subprocess.run(["pdftotext", "-layout", path, "-"],
                               capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
            if r.returncode == 0:
                pages_text = r.stdout.split("\f")
                for i, t in enumerate(pages_text):
                    out[i + 1] = t
        except Exception:  # noqa: BLE001
            pass
    return out


def extract_pdftotext(path, pages, page_map=None):
    page_map = page_map if page_map is not None else _pdftotext_pages(path, pages)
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
    """Try backends in priority order; an empty or failing engine falls through.

    A scanner-like or unusual PDF can make the first engine return zero blocks
    even though another backend reads it, so emptiness is treated like failure.
    """
    attempts = []
    if has_pymupdf():
        attempts.append(("pymupdf", extract_pymupdf))
    attempts.append(("pdftotext", lambda p, pg: extract_pdftotext(p, pg, page_map=_pdftotext_pages(p, pg))))

    def _plumber(p, pg):
        import pdfplumber  # noqa: F401
        return extract_pdfplumber(p, pg)
    attempts.append(("pdfplumber", _plumber))
    attempts.append(("pypdf", extract_pypdf))
    errors = []
    for engine, extractor in attempts:
        try:
            blocks, text_all = extractor(path, pages)
        except Exception as exc:  # noqa: BLE001
            errors.append("%s: %s" % (engine, exc))
            continue
        if blocks and any(str(b.get("text", "")).strip() for b in blocks):
            return engine, blocks, text_all
        errors.append("%s: no text blocks" % engine)
    # Nothing worked: return the last (empty) result so callers report no_text_layer.
    if attempts:
        engine, extractor = attempts[0]
        try:
            blocks, text_all = extractor(path, pages)
            return engine, blocks, text_all
        except Exception as exc:  # noqa: BLE001
            errors.append("%s: %s" % (engine, exc))
    raise RuntimeError("no PDF text backend produced text: %s" % "; ".join(errors))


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
                               capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
            if r.returncode == 0:
                for line in r.stdout.splitlines()[2:]:
                    parts = line.split()
                    if len(parts) >= 2 and parts[0].isdigit():
                        images.append({"page": int(parts[0]), "raw": line.strip()})
        except Exception:  # noqa: BLE001
            pass
    return images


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


if __name__ == "__main__":
    main()
