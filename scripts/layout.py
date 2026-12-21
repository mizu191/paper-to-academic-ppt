#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deterministic per-slide layout planner used by deck.py (standard library only)."""
import math


def text_units(value):
    return sum(1.0 if ord(ch) > 255 else 0.55 for ch in str(value or ""))


def estimate_lines(bullets, width_fraction=1.0):
    # Approximate 18pt text in a 16:9 content region; used for planning, not a
    # claim about PowerPoint's actual font metrics.
    capacity = max(12.0, 48.0 * width_fraction)
    lines = 0.0
    for bullet in bullets or []:
        lines += max(1.0, math.ceil(text_units(bullet) / capacity))
    return lines


def _split_horizontal(box, text_fraction, text_left=True):
    left, top, width, height = box
    gap = int(width * 0.025)
    text_width = int((width - gap) * text_fraction)
    visual_width = width - gap - text_width
    if text_left:
        return ((left, top, text_width, height),
                (left + text_width + gap, top, visual_width, height))
    return ((left + visual_width + gap, top, text_width, height),
            (left, top, visual_width, height))


def _split_vertical(box, text_fraction, visual_top=True):
    left, top, width, height = box
    gap = int(height * 0.025)
    text_height = int((height - gap) * text_fraction)
    visual_height = height - gap - text_height
    if visual_top:
        return ((left, top + visual_height + gap, width, text_height),
                (left, top, width, visual_height))
    return ((left, top, width, text_height),
            (left, top + text_height + gap, width, visual_height))


def plan(spec, box, image_aspects=None):
    """Return text/visual boxes, arrangement name and planning warnings.

    The planner changes geometry only; scientific text and template typography are
    left to the author/template. Wide evidence gets a horizontal band, tall
    evidence gets a side column, and dense tables never share a narrow text column.
    """
    bullets = [str(x) for x in spec.get("bullets", []) or []]
    images = []
    if isinstance(spec.get("image"), dict):
        images.append(spec["image"])
    images.extend(x for x in (spec.get("images") or []) if isinstance(x, dict))
    table = spec.get("table") if isinstance(spec.get("table"), dict) else None
    aspects = [x for x in (image_aspects or []) if x and x > 0]
    aspect = aspects[0] if aspects else None
    has_visual = bool(images or table)
    warnings = []
    if not has_visual:
        return {"arrangement": "text_only", "text_box": box, "visual_box": None,
                "image_box": None, "table_box": None, "warnings": warnings}
    if not bullets:
        visual_box = box
        text_box = None
        arrangement = "visual_grid" if len(images) > 1 else ("table_full" if table and not images else "visual_hero")
    else:
        chars = sum(text_units(x) for x in bullets)
        many_rows = bool(table and len(table.get("rows", []) or []) >= 4)
        wide = bool(aspect and aspect >= 1.55)
        if len(images) >= 3 or many_rows or (wide and len(images) == 1):
            text_fraction = min(0.46, max(0.25, 0.24 + chars / 1100.0))
            text_box, visual_box = _split_vertical(box, text_fraction, visual_top=True)
            arrangement = "evidence_top" if not many_rows else "table_top"
        else:
            text_fraction = min(0.50, max(0.32, 0.31 + chars / 1200.0))
            if aspect and aspect <= 0.72:
                text_fraction = max(text_fraction, 0.43)
            text_box, visual_box = _split_horizontal(box, text_fraction, text_left=True)
            arrangement = "evidence_right"
        lines = estimate_lines(bullets, text_fraction)
        if lines > 8:
            warnings.append("dense_text: approximately %.1f bullet lines; rewrite or split before final rendering" % lines)

    image_box = table_box = visual_box
    if images and table:
        left, top, width, height = visual_box
        gap = int(width * 0.025)
        image_width = int((width - gap) * 0.46)
        image_box = (left, top, image_width, height)
        table_box = (left + image_width + gap, top, width - image_width - gap, height)
    return {"arrangement": arrangement, "text_box": text_box, "visual_box": visual_box,
            "image_box": image_box, "table_box": table_box, "warnings": warnings}
