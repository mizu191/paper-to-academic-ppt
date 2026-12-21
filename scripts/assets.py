#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Selectively harvest figure/table assets described by a blocks.json file.

Usage:
    python assets.py harvest paper.pdf --blocks blocks.json \
        --outdir runtime-assets --manifest assets.json [--max-pages 10] [--dpi 160]

Only pages with a caption block are rendered.  PyMuPDF permits conservative
crops; pdftoppm is a full-page, needs-review fallback.  The module deliberately
has no required third-party dependency.
"""

import argparse
import json
import math
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from typing import Any, Iterable, Sequence


# A caption must start a block or a line and have a label/number.  This avoids
# treating phrases such as "as shown in the figure" as captions.
_CAPTION_RE = re.compile(
    r"(?im)^[\t \ufeff]*(?P<label>Fig(?:ure)?\.?|Table|图|表)"
    r"[\t ]*(?P<number>"
    r"[A-Za-z]?\d+[A-Za-z]?(?:[.-]\d+[A-Za-z]?)*"
    r"|[IVXLCDM]+|[一二三四五六七八九十百千万]+)"
    r"(?=$|[\s:：.\-–—|()（）])"
)
_LOCATOR_RE = re.compile(r"(?i)^p(\d+)b(\d+)$")
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


@dataclass(frozen=True)
class Caption:
    kind: str
    text: str
    page: int
    locator: str
    block_index: int
    bbox: Any
    order: int


def _import_fitz() -> Any | None:
    """Return PyMuPDF's module, accepting both supported import names."""
    try:
        import fitz  # type: ignore
        if all(hasattr(fitz, name) for name in ("open", "Matrix", "Rect")):
            return fitz
    except Exception:  # noqa: BLE001 - an optional binary module can fail at import
        pass
    try:
        import pymupdf  # type: ignore
        if all(hasattr(pymupdf, name) for name in ("open", "Matrix", "Rect")):
            return pymupdf
    except Exception:  # noqa: BLE001
        pass
    return None


def _caption_kind(text: str) -> str | None:
    match = _CAPTION_RE.search(text or "")
    if not match:
        return None
    label = match.group("label").casefold()
    if label in {"表", "table"}:
        return "table"
    return "figure"


def _as_page(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        page = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return page if page > 0 else None


def _as_index(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        index = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return index if index >= 0 else None


def _load_blocks(path: Path) -> list[Any]:
    with path.open("r", encoding="utf-8-sig") as handle:
        data = json.load(handle)
    if isinstance(data, dict):
        data = data.get("blocks")
    if not isinstance(data, list):
        raise ValueError("blocks JSON must be a list or an object containing a 'blocks' list")
    return data


def _discover_captions(blocks: Sequence[Any]) -> tuple[list[Caption], list[str], list[str]]:
    captions: list[Caption] = []
    warnings: list[str] = []
    problems: list[str] = []
    for order, block in enumerate(blocks):
        if not isinstance(block, dict):
            warnings.append("blocks: ignored non-object block at index %d" % order)
            continue
        text = block.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        kind = _caption_kind(text)
        if kind is None:
            continue
        page = _as_page(block.get("page"))
        if page is None:
            problems.append(
                "input-error: caption block at index %d has no valid positive page" % order
            )
            continue
        locator_value = block.get("locator")
        locator = str(locator_value).strip() if locator_value is not None else ""
        locator_match = _LOCATOR_RE.match(locator)
        block_index = _as_index(block.get("block"))
        if block_index is None and locator_match:
            block_index = _as_index(locator_match.group(2))
        if block_index is None:
            block_index = order
        if not locator:
            locator = "p%db%d" % (page, block_index)
        captions.append(
            Caption(
                kind=kind,
                text=text.strip(),
                page=page,
                locator=locator,
                block_index=block_index,
                bbox=block.get("bbox"),
                order=order,
            )
        )
    captions.sort(key=lambda caption: (caption.page, caption.order))
    return captions, warnings, problems


def _rect(value: Any, allow_thin: bool = False) -> tuple[float, float, float, float] | None:
    """Convert a PDF rectangle to finite x0/y0/x1/y1 floats."""
    if isinstance(value, dict):
        value = [value.get(axis) for axis in ("x0", "y0", "x1", "y1")]
    elif not isinstance(value, (list, tuple)) and all(
        hasattr(value, axis) for axis in ("x0", "y0", "x1", "y1")
    ):
        value = [value.x0, value.y0, value.x1, value.y1]
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    try:
        x0, y0, x1, y1 = (float(part) for part in value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not all(math.isfinite(part) for part in (x0, y0, x1, y1)):
        return None
    x0, x1 = min(x0, x1), max(x0, x1)
    y0, y1 = min(y0, y1), max(y0, y1)
    if allow_thin:
        if x1 - x0 <= 0 or y1 - y0 < 0:
            return None
        if y1 == y0:
            y0, y1 = y0 - 0.5, y1 + 0.5
    elif x1 <= x0 or y1 <= y0:
        return None
    return x0, y0, x1, y1


def _intersect_page(
    rect: tuple[float, float, float, float],
    page: tuple[float, float, float, float],
) -> tuple[float, float, float, float] | None:
    x0 = max(rect[0], page[0])
    y0 = max(rect[1], page[1])
    x1 = min(rect[2], page[2])
    y1 = min(rect[3], page[3])
    return (x0, y0, x1, y1) if x1 > x0 and y1 > y0 else None


def _union(rectangles: Iterable[tuple[float, float, float, float]]) -> tuple[float, float, float, float]:
    rects = list(rectangles)
    return (
        min(rect[0] for rect in rects),
        min(rect[1] for rect in rects),
        max(rect[2] for rect in rects),
        max(rect[3] for rect in rects),
    )


def _width(rect: tuple[float, float, float, float]) -> float:
    return rect[2] - rect[0]


def _height(rect: tuple[float, float, float, float]) -> float:
    return rect[3] - rect[1]


def _horizontal_gap(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    if a[2] < b[0]:
        return b[0] - a[2]
    if b[2] < a[0]:
        return a[0] - b[2]
    return 0.0


def _rect_distance(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    dx = _horizontal_gap(a, b)
    if a[3] < b[1]:
        dy = b[1] - a[3]
    elif b[3] < a[1]:
        dy = a[1] - b[3]
    else:
        dy = 0.0
    return math.hypot(dx, dy)


def _deduplicate_rects(
    rectangles: Iterable[tuple[float, float, float, float]],
) -> list[tuple[float, float, float, float]]:
    seen: set[tuple[float, float, float, float]] = set()
    result = []
    for rect in rectangles:
        key = tuple(round(value, 2) for value in rect)
        if key not in seen:
            seen.add(key)
            result.append(rect)
    return result


def _related_group(
    candidates: Sequence[tuple[float, float, float, float]],
    seed: tuple[float, float, float, float],
    max_distance: float = 24.0,
) -> list[tuple[float, float, float, float]]:
    """Grow a graphic through adjacent raster/vector rectangles."""
    remaining = [rect for rect in candidates if rect != seed]
    group = [seed]
    changed = True
    while changed:
        changed = False
        current = _union(group)
        for rect in list(remaining):
            if _rect_distance(rect, current) <= max_distance:
                group.append(rect)
                remaining.remove(rect)
                current = _union(group)
                changed = True
    return group


def _nearby_text(
    caption: tuple[float, float, float, float],
    graphic: tuple[float, float, float, float],
    texts: Sequence[tuple[float, float, float, float]],
    kind: str,
    side: str,
) -> list[tuple[float, float, float, float]]:
    """Include axis/table labels, but not distant prose paragraphs."""
    selected = []
    for text in texts:
        if _rect_distance(text, caption) == 0 and abs(text[1] - caption[1]) < 1.0:
            continue
        if _width(text) <= 0 or _height(text) > 180:
            continue
        if kind == "figure":
            if text[1] >= caption[1] - 1:
                continue
            # Tick labels and axis titles can sit just outside the graphic.
            if _rect_distance(text, graphic) <= 30 and _horizontal_gap(text, graphic) <= 36:
                selected.append(text)
        else:
            if side == "below":
                in_table_band = text[1] >= caption[3] - 2 and text[3] <= graphic[3] + 16
            else:
                in_table_band = text[3] <= caption[1] + 2 and text[1] >= graphic[1] - 16
            if in_table_band and _horizontal_gap(text, graphic) <= 40:
                selected.append(text)
            elif _rect_distance(text, graphic) <= 12:
                selected.append(text)
    return _deduplicate_rects(selected)


def _plan_crop(
    kind: str,
    caption_value: Any,
    page: tuple[float, float, float, float],
    rasters: Sequence[tuple[float, float, float, float]],
    drawings: Sequence[tuple[float, float, float, float]],
    texts: Sequence[tuple[float, float, float, float]],
) -> tuple[tuple[float, float, float, float], bool, str]:
    """Return crop, needs_review, and an honest review/fallback reason."""
    caption = _rect(caption_value)
    if caption is None:
        return page, True, "caption bbox unavailable; rendered the full relevant page"
    caption = _intersect_page(caption, page)
    if caption is None:
        return page, True, "caption bbox is outside the page; rendered the full relevant page"

    page_area = _width(page) * _height(page)
    graphics = []
    for rect in list(rasters) + list(drawings):
        clipped = _intersect_page(rect, page)
        if clipped is None or _width(clipped) < 1 or _height(clipped) < 0.5:
            continue
        # Page backgrounds and full-page rules do not locate a particular asset.
        if _width(clipped) * _height(clipped) > page_area * 0.92:
            continue
        if _horizontal_gap(clipped, caption) > _width(page) * 0.22:
            continue
        graphics.append(clipped)
    graphics = _deduplicate_rects(graphics)
    raster_set = set(rasters)
    tolerance = max(2.0, _height(caption) * 0.35)
    above = [
        rect for rect in graphics
        if rect[3] <= caption[1] + tolerance
        and caption[1] - rect[3] <= _height(page) * 0.28
    ]
    below = [
        rect for rect in graphics
        if rect[1] >= caption[3] - tolerance
        and rect[1] - caption[3] <= _height(page) * 0.32
    ]

    review = False
    if kind == "figure":
        substantial = [
            rect for rect in above
            if rect in raster_set or (_width(rect) >= 8 and _height(rect) >= 6
                                      and _width(rect) * _height(rect) >= 64)
        ]
        if not substantial:
            # Some layouts put the figure caption above the graphic (table
            # convention).  Crop that candidate precisely but flag it, since the
            # association is less certain than the caption-below convention.
            substantial_below = [
                rect for rect in below
                if rect in raster_set or (_width(rect) >= 8 and _height(rect) >= 6
                                          and _width(rect) * _height(rect) >= 64)
            ]
            if not substantial_below:
                return page, True, "no nearby substantial graphic above the figure caption; rendered the full page"
            seed = min(
                substantial_below,
                key=lambda rect: (max(0.0, rect[1] - caption[3]), _horizontal_gap(rect, caption),
                                  -(_width(rect) * _height(rect))),
            )
            group = _related_group(below, seed)
            graphic = _union(group)
            labels = _nearby_text(caption, graphic, texts, kind, "below")
            crop = _union([caption, graphic] + labels)
            margin = 6.0
            crop = _intersect_page((crop[0] - margin, crop[1] - margin, crop[2] + margin, crop[3] + margin), page)
            if crop is None or _width(crop) * _height(crop) > page_area * 0.90:
                return page, True, "caption-above candidate was unusable; rendered the full page"
            return crop, True, "figure caption found above the graphic; crop needs review"
        seed = min(
            substantial,
            key=lambda rect: (
                max(0.0, caption[1] - rect[3]),
                _horizontal_gap(rect, caption),
                -(_width(rect) * _height(rect)),
            ),
        )
        group = _related_group(above, seed)
        graphic = _union(group)
        side = "above"
    else:
        if above and below:
            return page, True, "graphics occur both above and below the table caption; rendered the full page"
        side = "below" if below else "above"
        candidates = below or above
        if not candidates:
            return page, True, "no nearby table graphic on either side of the caption; rendered the full page"
        if side == "below":
            seed = min(candidates, key=lambda rect: (rect[1] - caption[3], _horizontal_gap(rect, caption)))
        else:
            seed = min(candidates, key=lambda rect: (caption[1] - rect[3], _horizontal_gap(rect, caption)))
            review = True
        group = _related_group(candidates, seed, max_distance=28.0)
        graphic = _union(group)
        # Vector-only tables and caption-above/below ambiguity warrant inspection.
        if not any(rect in raster_set for rect in group):
            review = True

    labels = _nearby_text(caption, graphic, texts, kind, side)
    if kind == "table" and not any(rect in raster_set for rect in group) and not labels:
        return page, True, "table rules were found but table text bounds were uncertain; rendered the full page"
    crop = _union([caption, graphic] + labels)
    margin = 6.0
    crop = (crop[0] - margin, crop[1] - margin, crop[2] + margin, crop[3] + margin)
    clipped = _intersect_page(crop, page)
    if clipped is None:
        return page, True, "candidate crop was outside the page; rendered the full page"
    crop = clipped
    if _width(crop) * _height(crop) > page_area * 0.90 or _height(crop) > _height(page) * 0.88:
        return page, True, "candidate crop was nearly the whole page; retained the full page for review"
    reason = "table crop needs review" if kind == "table" and review else "graphic and caption cropped"
    return crop, review, reason


def _page_graphics(
    page: Any,
    page_number: int,
    blocks: Sequence[Any],
) -> tuple[list[tuple[float, float, float, float]], list[tuple[float, float, float, float]],
           list[tuple[float, float, float, float]], list[str]]:
    rasters = []
    drawings = []
    texts = []
    warnings = []
    for block in blocks:
        if not isinstance(block, dict) or _as_page(block.get("page")) != page_number:
            continue
        block_type = block.get("type", 0)
        rect = _rect(block.get("bbox"), allow_thin=True)
        if rect is None:
            continue
        if block_type == 1 or str(block_type).casefold() in {"image", "raster"}:
            rasters.append(rect)
        elif isinstance(block.get("text"), str) and block.get("text").strip():
            texts.append(rect)
    try:
        text_dict = page.get_text("dict")
        for block in text_dict.get("blocks", []):
            rect = _rect(block.get("bbox"), allow_thin=True)
            if rect is None:
                continue
            if block.get("type") == 1:
                rasters.append(rect)
            elif block.get("type") == 0:
                texts.append(rect)
    except Exception as exc:  # noqa: BLE001
        warnings.append("p%d: could not inspect raster/text blocks (%s)" % (page_number, exc))
    try:
        for drawing in page.get_drawings():
            rect = _rect(drawing.get("rect"), allow_thin=True)
            if rect is not None:
                drawings.append(rect)
    except Exception as exc:  # noqa: BLE001
        warnings.append("p%d: could not inspect vector drawings (%s)" % (page_number, exc))
    return _deduplicate_rects(rasters), _deduplicate_rects(drawings), _deduplicate_rects(texts), warnings


def _validate_png(path: Path) -> tuple[int, int]:
    """Validate a nonempty PNG and return dimensions, with a stdlib fallback."""
    if not path.is_file() or path.stat().st_size <= 0:
        raise ValueError("PNG is missing or empty: %s" % path)
    try:
        from PIL import Image  # type: ignore
    except Exception:  # noqa: BLE001
        Image = None
    if Image is not None:
        with Image.open(path) as image:
            if image.format != "PNG":
                raise ValueError("rendered file is not PNG: %s" % path)
            width, height = image.size
            image.verify()
    else:
        with path.open("rb") as handle:
            header = handle.read(33)
        if len(header) < 33 or header[:8] != _PNG_SIGNATURE or header[12:16] != b"IHDR":
            raise ValueError("invalid PNG header: %s" % path)
        if struct.unpack(">I", header[8:12])[0] != 13:
            raise ValueError("invalid PNG IHDR length: %s" % path)
        width, height = struct.unpack(">II", header[16:24])
    if width <= 0 or height <= 0:
        raise ValueError("PNG has invalid dimensions %sx%s: %s" % (width, height, path))
    return int(width), int(height)


def _atomic_copy(source: Path, destination: Path) -> None:
    descriptor, temporary_name = tempfile.mkstemp(
        prefix="." + destination.name + ".", suffix=".tmp", dir=str(destination.parent)
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as target, source.open("rb") as src:
            shutil.copyfileobj(src, target)
        os.replace(temporary, destination)
    finally:
        if temporary.exists():
            temporary.unlink()


def _basic_pdf_check(path: Path) -> None:
    """Catch missing/obviously invalid PDFs before a no-caption early exit."""
    if not path.is_file():
        raise ValueError("PDF does not exist or is not a file: %s" % path)
    if path.stat().st_size < 16:
        raise ValueError("PDF is empty or too small: %s" % path)
    with path.open("rb") as handle:
        beginning = handle.read(1024)
        if b"%PDF-" not in beginning:
            raise ValueError("input does not have a PDF header: %s" % path)
        handle.seek(max(0, path.stat().st_size - 4096))
        ending = handle.read()
    if b"%%EOF" not in ending:
        raise ValueError("PDF has no end-of-file marker: %s" % path)


def _base_item(caption: Caption, used_ids: set[str]) -> dict[str, Any]:
    prefix = "fig" if caption.kind == "figure" else "tab"
    stem = "%s-p%03d-b%02d" % (prefix, caption.page, caption.block_index)
    item_id = stem
    serial = 2
    while item_id in used_ids:
        item_id = "%s-%02d" % (stem, serial)
        serial += 1
    used_ids.add(item_id)
    return {
        "id": item_id,
        "kind": caption.kind,
        "caption": caption.text,
        "locator": caption.locator,
        "page": caption.page,
        "crop_box": None,
        "needs_review": True,
    }


def _write_manifest(path: Path, manifest: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix="." + path.name + ".", suffix=".tmp", dir=str(path.parent)
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(manifest, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _finish(
    code: int,
    manifest_path: Path,
    manifest: dict[str, Any],
    no_captions: bool = False,
) -> int:
    try:
        _write_manifest(manifest_path, manifest)
    except Exception as exc:  # noqa: BLE001
        print("assets: cannot write manifest %s: %s" % (manifest_path, exc), file=sys.stderr)
        print(json.dumps({"status": "error", "manifest": str(manifest_path)}, ensure_ascii=False))
        return 1
    usable = sum(1 for item in manifest["items"] if item.get("path"))
    status = "error" if code else ("no-captions" if no_captions else "ok")
    print(json.dumps({
        "status": status,
        "engine": manifest["engine"],
        "items": usable,
        "problems": manifest["problems"],
        "warnings": manifest["warnings"],
        "manifest": str(manifest_path),
    }, ensure_ascii=False))
    return code


def harvest(
    pdf_path: str | os.PathLike[str],
    blocks_path: str | os.PathLike[str],
    outdir: str | os.PathLike[str],
    manifest_path: str | os.PathLike[str],
    max_pages: int = 10,
    dpi: int = 160,
) -> int:
    """Harvest selected caption pages and return the specified process status."""
    pdf = Path(pdf_path).expanduser().resolve()
    blocks_file = Path(blocks_path).expanduser().resolve()
    output_dir = Path(outdir).expanduser().resolve()
    manifest_file = Path(manifest_path).expanduser().resolve()
    manifest: dict[str, Any] = {
        "pdf": str(pdf),
        "engine": "none",
        "items": [],
        "problems": [],
        "warnings": [],
    }
    if max_pages <= 0:
        manifest["problems"].append("input-error: --max-pages must be positive")
        return _finish(1, manifest_file, manifest)
    if dpi <= 0 or dpi > 1200:
        manifest["problems"].append("input-error: --dpi must be between 1 and 1200")
        return _finish(1, manifest_file, manifest)
    try:
        _basic_pdf_check(pdf)
        blocks = _load_blocks(blocks_file)
        output_dir.mkdir(parents=True, exist_ok=True)
        if not output_dir.is_dir():
            raise ValueError("outdir is not a directory: %s" % output_dir)
    except Exception as exc:  # noqa: BLE001
        manifest["problems"].append("input-error: %s" % exc)
        return _finish(1, manifest_file, manifest)

    captions, warnings, problems = _discover_captions(blocks)
    manifest["warnings"].extend(warnings)
    manifest["problems"].extend(problems)
    fitz = _import_fitz()
    document = None
    pdftoppm = None
    if fitz is not None:
        manifest["engine"] = "pymupdf"
        try:
            document = fitz.open(str(pdf))
            if getattr(document, "needs_pass", False):
                raise ValueError("encrypted PDF requires a password")
            len(document)
        except Exception as exc:  # noqa: BLE001
            manifest["problems"].append("input-error: cannot open PDF with PyMuPDF: %s" % exc)
            if document is not None:
                try:
                    document.close()
                except Exception:  # noqa: BLE001
                    pass
            return _finish(1, manifest_file, manifest)
    else:
        pdftoppm = shutil.which("pdftoppm")
        if pdftoppm:
            manifest["engine"] = "pdftoppm"

    if not captions:
        if document is not None:
            document.close()
        if manifest["problems"]:
            return _finish(1, manifest_file, manifest)
        manifest["warnings"].append(
            "no-captions: no Fig./Figure/Table/图/表 caption blocks were found; no pages rendered"
        )
        return _finish(0, manifest_file, manifest, no_captions=True)

    selected_pages = sorted({caption.page for caption in captions})
    if len(selected_pages) > max_pages:
        skipped = selected_pages[max_pages:]
        selected_pages = selected_pages[:max_pages]
        manifest["warnings"].append(
            "max-pages: rendered only %d selected page(s); skipped caption pages %s"
            % (max_pages, ", ".join(str(page) for page in skipped))
        )
    selected = [caption for caption in captions if caption.page in set(selected_pages)]
    used_ids: set[str] = set()
    pairs = [(caption, _base_item(caption, used_ids)) for caption in selected]
    manifest["items"] = [item for _, item in pairs]

    if document is not None:
        page_count = len(document)
        out_of_range = [page for page in selected_pages if page > page_count]
        for page in out_of_range:
            manifest["problems"].append(
                "input-error: caption page %d exceeds PDF page count %d" % (page, page_count)
            )
        try:
            with tempfile.TemporaryDirectory(prefix=".assets-", dir=str(output_dir)) as temporary_dir:
                temporary = Path(temporary_dir)
                render_serial = 0
                for page_number in selected_pages:
                    if page_number > page_count:
                        continue
                    page_pairs = [(caption, item) for caption, item in pairs if caption.page == page_number]
                    try:
                        page = document.load_page(page_number - 1)
                        page_rect = _rect(page.rect)
                        if page_rect is None:
                            raise ValueError("page has an invalid rectangle")
                    except Exception as exc:  # noqa: BLE001
                        manifest["problems"].append("render-error: p%d: %s" % (page_number, exc))
                        continue
                    rasters, drawings, texts, page_warnings = _page_graphics(page, page_number, blocks)
                    manifest["warnings"].extend(page_warnings)
                    for caption, item in page_pairs:
                        crop, needs_review, reason = _plan_crop(
                            caption.kind, caption.bbox, page_rect, rasters, drawings, texts
                        )
                        render_serial += 1
                        temporary_png = temporary / ("render-%04d.png" % render_serial)
                        try:
                            matrix = fitz.Matrix(dpi / 72.0, dpi / 72.0)
                            pixmap = page.get_pixmap(
                                matrix=matrix, clip=fitz.Rect(*crop), alpha=False
                            )
                            pixmap.save(str(temporary_png))
                            width, height = _validate_png(temporary_png)
                            destination = output_dir / (item["id"] + ".png")
                            _atomic_copy(temporary_png, destination)
                            item.update({
                                "path": str(destination),
                                "crop_box": [round(value, 2) for value in crop],
                                "needs_review": bool(needs_review),
                                "width": width,
                                "height": height,
                            })
                            if needs_review:
                                manifest["warnings"].append("%s: %s" % (item["id"], reason))
                        except Exception as exc:  # noqa: BLE001
                            manifest["problems"].append(
                                "render-error: %s: %s" % (item["id"], exc)
                            )
        except Exception as exc:  # noqa: BLE001
            manifest["problems"].append("render-error: %s" % exc)
        finally:
            document.close()
    else:
        if not pdftoppm:
            manifest["problems"].append(
                "render-error: neither PyMuPDF nor pdftoppm is available for caption pages"
            )
            return _finish(1, manifest_file, manifest)
        try:
            with tempfile.TemporaryDirectory(prefix=".assets-", dir=str(output_dir)) as temporary_dir:
                temporary = Path(temporary_dir)
                for page_number in selected_pages:
                    page_pairs = [(caption, item) for caption, item in pairs if caption.page == page_number]
                    prefix = temporary / ("page-p%03d" % page_number)
                    command = [
                        pdftoppm,
                        "-f", str(page_number),
                        "-l", str(page_number),
                        "-singlefile",
                        "-r", str(dpi),
                        "-png",
                        str(pdf),
                        str(prefix),
                    ]
                    try:
                        result = subprocess.run(
                            command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            timeout=180, check=False,
                        )
                    except Exception as exc:  # noqa: BLE001
                        manifest["problems"].append("render-error: p%d: %s" % (page_number, exc))
                        continue
                    if result.returncode != 0:
                        detail = result.stderr.decode("utf-8", errors="replace").strip()
                        manifest["problems"].append(
                            "render-error: pdftoppm failed for p%d (exit %d): %s"
                            % (page_number, result.returncode, detail)
                        )
                        continue
                    rendered = prefix.with_suffix(".png")
                    try:
                        width, height = _validate_png(rendered)
                    except Exception as exc:  # noqa: BLE001
                        manifest["problems"].append("render-error: p%d: %s" % (page_number, exc))
                        continue
                    for _, item in page_pairs:
                        destination = output_dir / (item["id"] + ".png")
                        try:
                            _atomic_copy(rendered, destination)
                            _validate_png(destination)
                            item.update({
                                "path": str(destination),
                                "crop_box": None,
                                "needs_review": True,
                                "width": width,
                                "height": height,
                            })
                            manifest["warnings"].append(
                                "%s: pdftoppm produced a full-page candidate; precise crop requires review"
                                % item["id"]
                            )
                        except Exception as exc:  # noqa: BLE001
                            manifest["problems"].append(
                                "render-error: %s: %s" % (item["id"], exc)
                            )
        except Exception as exc:  # noqa: BLE001
            manifest["problems"].append("render-error: %s" % exc)

    usable = any(item.get("path") for item in manifest["items"])
    code = 1 if manifest["problems"] or not usable else 0
    return _finish(code, manifest_file, manifest)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    harvest_parser = subparsers.add_parser("harvest", help="render only caption-bearing PDF pages")
    harvest_parser.add_argument("pdf")
    harvest_parser.add_argument("--blocks", required=True)
    harvest_parser.add_argument("--outdir", required=True)
    harvest_parser.add_argument("--manifest", required=True)
    harvest_parser.add_argument("--max-pages", type=int, default=10)
    harvest_parser.add_argument("--dpi", type=int, default=160)
    args = parser.parse_args(argv)
    if args.command == "harvest":
        return harvest(
            args.pdf, args.blocks, args.outdir, args.manifest,
            max_pages=args.max_pages, dpi=args.dpi,
        )
    return 1


if __name__ == "__main__":
    sys.exit(main())
