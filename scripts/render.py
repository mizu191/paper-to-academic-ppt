#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""渲染与核验：PPTX→PDF→逐页 PNG；无 Office 时生成明确标注的诊断预览。

用法:
  render.py office <pptx> -o outdir [--png] [--pdf] [--dpi 150]
  render.py preview <deck.json> -o outdir [--png] [--dpi 150]

office 只接受本次转换产生的 PDF，不挑选目录中的旧文件；页数不一致即失败。
preview 是 deck spec 的诊断渲染，不证明 PPTX 的 Office 版面已验收。
"""
import argparse
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


def _run(args, timeout=300, env=None):
    return subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, env=env)


def _which(cmd):
    return shutil.which(cmd)


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _pptx_pages(path):
    with zipfile.ZipFile(path) as z:
        return len([n for n in z.namelist()
                    if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)])


def _pdf_pages(path):
    if _which("pdfinfo"):
        r = _run(["pdfinfo", path], timeout=60)
        m = re.search(r"^Pages:\s+(\d+)", r.stdout, re.M)
        if r.returncode == 0 and m:
            return int(m.group(1))
    try:
        from pypdf import PdfReader
        return len(PdfReader(path).pages)
    except Exception:  # noqa: BLE001
        pass
    try:
        import fitz
        with fitz.open(path) as doc:
            return len(doc)
    except Exception:  # noqa: BLE001
        return None


def _version(args):
    try:
        r = _run(args, timeout=30)
        return (r.stdout or r.stderr).strip().splitlines()[0][:300]
    except Exception:  # noqa: BLE001
        return None


def _fonts(pdf):
    if not _which("pdffonts"):
        return []
    try:
        r = _run(["pdffonts", pdf], timeout=60)
        return [line.split()[0] for line in r.stdout.splitlines()[2:] if line.split()]
    except Exception:  # noqa: BLE001
        return []


def _powerpoint_convert(pptx, outdir):
    """Render through an installed Windows PowerPoint without path interpolation."""
    if os.name != "nt":
        return None, {}, "PowerPoint COM is only available on Windows"
    shell = _which("pwsh") or _which("powershell")
    if not shell:
        return None, {}, "PowerShell is unavailable for PowerPoint COM"
    output = os.path.join(outdir, os.path.splitext(os.path.basename(pptx))[0] + ".pdf")
    script = r'''
$ErrorActionPreference = 'Stop'
$app = $null
$pres = $null
try {
  $app = New-Object -ComObject PowerPoint.Application
  $app.DisplayAlerts = 1
  $pres = $app.Presentations.Open($env:PPT_RENDER_INPUT, $true, $true, $false)
  $pres.SaveAs($env:PPT_RENDER_OUTPUT, 32)
  Write-Output ("version=" + $app.Version)
  $pres.Close()
  $pres = $null
  $app.Quit()
  $app = $null
} finally {
  if ($pres) { $pres.Close() }
  if ($app) { $app.Quit() }
}
'''
    env = dict(os.environ, PPT_RENDER_INPUT=pptx, PPT_RENDER_OUTPUT=output)
    try:
        result = _run([shell, "-NoProfile", "-NonInteractive", "-Command", script], timeout=300, env=env)
    except Exception as exc:  # noqa: BLE001
        return None, {}, "PowerPoint COM invocation failed: %s" % exc
    meta = {"engine": "powerpoint-com", "renderer_returncode": result.returncode,
            "command": ["powerpoint-com", pptx]}
    first = (result.stdout or "").strip().splitlines()
    if first and first[0].startswith("version="):
        meta["renderer_version"] = first[0].split("=", 1)[1]
    if result.returncode != 0:
        return None, meta, "PowerPoint COM returned nonzero: %s" % (result.stderr or result.stdout)[:500]
    if not os.path.isfile(output) or os.path.getsize(output) == 0:
        return None, meta, "PowerPoint COM did not produce the expected PDF"
    return output, meta, None


def office(pptx, outdir, want_png=True, want_pdf=True, dpi=150):
    os.makedirs(outdir, exist_ok=True)
    pptx = os.path.abspath(pptx)
    outdir = os.path.abspath(outdir)
    base = os.path.splitext(os.path.basename(pptx))[0]
    report = {"engine": "soffice", "office_verified": False, "files": [],
              "problems": [], "warnings": [], "input": pptx}
    if not os.path.isfile(pptx):
        report["problems"].append("PPTX 不存在: %s" % pptx)
        return report
    report["input_sha256"] = _sha256(pptx)
    try:
        report["pptx_pages"] = _pptx_pages(pptx)
    except Exception as e:  # noqa: BLE001
        report["problems"].append("PPTX 无法读取: %s" % e)
        return report
    soffice = _which("soffice") or _which("libreoffice")
    if soffice:
        report["soffice_version"] = _version([soffice, "--version"])

    with tempfile.TemporaryDirectory(prefix=".render-", dir=outdir) as tmp:
        produced = None
        if soffice:
            profile = Path(tmp) / "profile"
            cmd = [soffice, "--headless", "-env:UserInstallation=" + profile.as_uri(),
                   "--convert-to", "pdf", "--outdir", tmp, pptx]
            report["command"] = cmd
            try:
                r = _run(cmd, timeout=300)
            except Exception as e:  # noqa: BLE001
                report["problems"].append("soffice 调用失败: %s" % e)
                return report
            report["renderer_returncode"] = r.returncode
            if r.returncode != 0:
                report["problems"].append("soffice 返回非零: %s" % (r.stderr or r.stdout)[:400])
                return report
            produced = os.path.join(tmp, base + ".pdf")
            if not os.path.isfile(produced) or os.path.getsize(produced) == 0:
                report["problems"].append("本次 soffice 未产出预期 PDF")
                return report
        else:
            produced, metadata, error = _powerpoint_convert(pptx, tmp)
            report.update(metadata)
            if error:
                report["problems"].append("no soffice/libreoffice；PowerPoint 备选渲染也未成功：%s" % error)
                return report
        pdf = os.path.join(outdir, base + ".pdf")
        shutil.copyfile(produced, pdf)
        report["pdf"] = pdf
        report["pdf_sha256"] = _sha256(pdf)
        report["pdf_pages"] = _pdf_pages(pdf)
        report["fonts"] = _fonts(pdf)
        if report["pdf_pages"] is None:
            report["problems"].append("无法读取 PDF 页数，不能完成 PPTX/PDF 页数核验")
        elif report["pdf_pages"] != report["pptx_pages"]:
            report["problems"].append("PDF 页数 %s != PPTX 页数 %s" %
                                      (report["pdf_pages"], report["pptx_pages"]))
        if want_pdf:
            report["files"].append(pdf)

        if want_png:
            pdftoppm = _which("pdftoppm")
            mutool = _which("mutool")
            png_tmp = os.path.join(tmp, "png")
            os.makedirs(png_tmp, exist_ok=True)
            prefix = os.path.join(png_tmp, "page")
            if pdftoppm:
                report["png_engine"] = "pdftoppm"
                report["pdftoppm_version"] = _version([pdftoppm, "-v"])
                r = _run([pdftoppm, "-r", str(dpi), "-png", pdf, prefix], timeout=300)
            elif mutool:
                report["png_engine"] = "mutool"
                r = _run([mutool, "draw", "-r", str(dpi), "-o", prefix + "-%d.png", pdf], timeout=300)
            else:
                report["problems"].append("pdftoppm/mutool 不可用，无法生成逐页 PNG")
                return report
            if r.returncode != 0:
                report["problems"].append("PDF→PNG 返回非零: %s" % (r.stderr or r.stdout)[:400])
                return report
            generated = sorted(glob.glob(os.path.join(png_tmp, "page*.png")))
            if not generated or any(os.path.getsize(x) == 0 for x in generated):
                report["problems"].append("未生成有效 PNG")
                return report
            report["png_pages"] = len(generated)
            if len(generated) != report["pptx_pages"]:
                report["problems"].append("PNG 页数 %d != PPTX 页数 %d" %
                                          (len(generated), report["pptx_pages"]))
            # 仅替换本渲染器同名前缀的旧输出，避免残页混入。
            for old in glob.glob(os.path.join(outdir, base + "-page-*.png")):
                if os.path.isfile(old):
                    os.remove(old)
            for i, src in enumerate(generated, 1):
                dest = os.path.join(outdir, "%s-page-%02d.png" % (base, i))
                shutil.copyfile(src, dest)
                report["files"].append(dest)
    report["dpi"] = dpi
    report["office_verified"] = not report["problems"]
    return report


def _wrap(text, width):
    text = str(text or "")
    lines, current, units = [], "", 0.0
    for ch in text:
        u = 1.0 if ord(ch) > 255 else 0.55
        if ch == "\n" or units + u > width:
            lines.append(current)
            current, units = "", 0.0
            if ch == "\n":
                continue
        current += ch
        units += u
    if current or not lines:
        lines.append(current)
    return lines


def _mpl_font():
    from matplotlib import font_manager
    installed = {f.name for f in font_manager.fontManager.ttflist}
    for name in ("Noto Sans CJK SC", "Noto Sans SC", "Source Han Sans SC",
                 "Microsoft YaHei", "SimHei", "WenQuanYi Micro Hei", "DejaVu Sans"):
        if name in installed:
            return name
    return "DejaVu Sans"


def preview(deck_path, outdir, want_png=True, dpi=150):
    """生成 deck spec 的 PDF/PNG 诊断预览；不声称完成 Office 渲染验收。"""
    os.makedirs(outdir, exist_ok=True)
    with open(deck_path, "r", encoding="utf-8") as f:
        deck = json.load(f)
    slides = deck.get("slides", []) if isinstance(deck, dict) else deck
    report = {"engine": "matplotlib-spec-preview", "office_verified": False,
              "preview_of": os.path.abspath(deck_path), "files": [], "problems": [], "warnings": []}
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.backends.backend_pdf import PdfPages
    except Exception as e:  # noqa: BLE001
        report["problems"].append("matplotlib 不可用，无法生成 PDF/PNG 诊断预览: %s" % e)
        return report
    font = _mpl_font()
    report["font"] = font
    ratio = deck.get("meta", {}).get("ratio", "16:9") if isinstance(deck, dict) else "16:9"
    figsize = (13.333, 7.5) if ratio == "16:9" else (10, 7.5)
    pdf_path = os.path.join(outdir, "deck-spec-preview.pdf")
    with PdfPages(pdf_path) as pdf:
        for i, spec in enumerate(slides):
            fig = plt.figure(figsize=figsize, facecolor="white")
            ax = fig.add_axes([0, 0, 1, 1])
            ax.set_xlim(0, 1)
            ax.set_ylim(0, 1)
            ax.axis("off")
            kind = spec.get("kind", "content")
            title_y = 0.60 if kind == "title" else 0.91
            title_size = 30 if kind == "title" else 22
            ax.text(0.5 if kind == "title" else 0.05, title_y,
                    "\n".join(_wrap(spec.get("title", ""), 32 if kind == "title" else 46)),
                    ha="center" if kind == "title" else "left", va="center",
                    fontsize=title_size, fontweight="bold", color="#1F3864", fontfamily=font)
            if spec.get("subtitle"):
                ax.text(0.5, 0.49, spec["subtitle"], ha="center", fontsize=16,
                        color="#595959", fontfamily=font)
            bullets = spec.get("bullets", []) or []
            images = ([spec["image"]] if isinstance(spec.get("image"), dict) else []) + list(spec.get("images", []) or [])
            has_visual = bool(images or spec.get("table"))
            text_width = 0.42 if has_visual and bullets else 0.88
            y = 0.76
            for bullet in bullets:
                lines = _wrap(bullet, int(36 * text_width / 0.88))
                ax.text(0.07, y, "• " + "\n  ".join(lines), va="top", fontsize=14,
                        color="#222222", fontfamily=font)
                y -= 0.10 * len(lines)
            if has_visual:
                x0, x1 = (0.52, 0.95) if bullets else (0.08, 0.92)
                if images:
                    path = images[0].get("path")
                    try:
                        img = plt.imread(path)
                        iax = fig.add_axes([x0, 0.26, x1 - x0, 0.48])
                        iax.imshow(img)
                        iax.axis("off")
                    except Exception as e:  # noqa: BLE001
                        report["problems"].append("%s: 预览图片失败: %s" % (spec.get("id"), e))
                if isinstance(spec.get("table"), dict):
                    data = spec["table"]
                    cell_text = [data.get("headers", [])] + list(data.get("rows", []))
                    tax = fig.add_axes([x0, 0.27, x1 - x0, 0.45])
                    tax.axis("off")
                    tax.table(cellText=cell_text, loc="center", cellLoc="left")
            source = spec.get("source") if isinstance(spec.get("source"), dict) else {}
            if source.get("locator"):
                ax.text(0.05, 0.05, "来源：%s" % source["locator"], fontsize=9,
                        color="#595959", fontfamily=font)
            ax.text(0.95, 0.02, "DIAGNOSTIC SPEC PREVIEW", ha="right", fontsize=7,
                    color="#999999")
            pdf.savefig(fig)
            if want_png:
                png = os.path.join(outdir, "slide%02d.png" % (i + 1))
                fig.savefig(png, dpi=dpi)
                report["files"].append(png)
            plt.close(fig)
    report["files"].insert(0, pdf_path)
    report["pdf_pages"] = len(slides)
    report["problems"].append("仅完成 deck spec 诊断渲染；PPTX 尚未通过 Office 导出验收")
    return report


def _emit(report):
    print(json.dumps(report, ensure_ascii=False, indent=2))
    sys.exit(0 if not report["problems"] else 1)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    o = sub.add_parser("office")
    o.add_argument("pptx")
    o.add_argument("-o", "--out", required=True)
    o.add_argument("--png", action="store_true")
    o.add_argument("--pdf", action="store_true")
    o.add_argument("--dpi", type=int, default=150)
    o.set_defaults(fn=lambda a: _emit(office(a.pptx, a.out, want_png=a.png or not a.pdf,
                                             want_pdf=True, dpi=a.dpi)))
    p = sub.add_parser("preview")
    p.add_argument("deck")
    p.add_argument("-o", "--out", required=True)
    p.add_argument("--png", action="store_true")
    p.add_argument("--dpi", type=int, default=150)
    p.set_defaults(fn=lambda a: _emit(preview(a.deck, a.out, want_png=a.png, dpi=a.dpi)))
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
