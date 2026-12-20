#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""deck 级合规实测：产出可写入 compliance_checks 的量化数字。

用法:
  quality.py check <deck.json> <paper.txt> [--max-pages N] [--json]
"""
import argparse
import json
import re
import sys


def load_text(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    except Exception:  # noqa: BLE001
        return ""


def count_words(s):
    # 中文按字符、英文按词近似
    zh = len(re.findall(r"[\u4e00-\u9fff]", s or ""))
    en = len(re.findall(r"[A-Za-z0-9]+(?:[._-][A-Za-z0-9]+)*", s or ""))
    return zh + en


def estimate_overflow(title, bullets, title_pt=28, body_pt=18,
                      box_w_in=12.3, title_h_in=1.0, body_h_in=3.5):
    """按字号与文本框尺寸估算是否溢出。

    返回 (title_chars, body_chars, title_limit, body_limit, overflow)。
    每字宽≈字号 pt，行高≈1.4×字号。
    """
    def limit(w_in, h_in, pt):
        chars_per_line = max(1, int(w_in * 72 / pt))
        lines = max(1, int(h_in * 72 / (pt * 1.4)))
        return chars_per_line * lines
    tc = count_words(title)
    bc = sum(count_words(b) for b in bullets)
    tl = limit(box_w_in, title_h_in, title_pt)
    bl = limit(box_w_in, body_h_in, body_pt)
    overflow = tc > tl or bc > bl
    return tc, bc, tl, bl, overflow


def check(deck, paper_text, max_pages=None):
    slides = deck.get("slides", []) if isinstance(deck, dict) else deck
    checks = []
    problems = []

    # 页数
    n = len(slides)
    checks.append({"check": "page_count", "value": n,
                   "limit": max_pages,
                   "pass": (max_pages is None) or n <= max_pages})
    if max_pages and n > max_pages:
        problems.append("页数 %d 超上限 %d" % (n, max_pages))

    # 每页标题 + 字数 + 溢出估算
    per_slide_words = []
    overflow_slides = []
    for i, s in enumerate(slides):
        title = s.get("title", "")
        bullets = s.get("bullets", []) or []
        tc, bc, tl, bl, ovf = estimate_overflow(title, bullets)
        per_slide_words.append({"slide": i + 1, "title_chars": tc, "body_chars": bc,
                                "title_limit": tl, "body_limit": bl,
                                "bullets": len(bullets), "overflow": ovf})
        if ovf:
            overflow_slides.append(i + 1)
    checks.append({"check": "per_slide_char_count", "value": per_slide_words,
                   "overflow_slides": overflow_slides,
                   "pass": not overflow_slides})

    # 标题是结论句（以标点结尾，或含结论性动词/系词；纯名词短语判为非主张）
    claim_hints = ["表明", "显示", "发现", "提出", "实现", "达到", "提升", "降低", "优于",
                   "证实", "验证", "支持", "揭示", "是", "为", "可", "能", "导致", "促进",
                   "抑制", "减少", "增加", "贡献", "证明", "提高", "改善", "显著", "有效", "相比"]
    non_sentence = []
    for i, s in enumerate(slides):
        t = (s.get("title") or "").strip()
        if s.get("kind") in ("title", "section", "thankyou"):
            continue
        is_claim = t.endswith((".", "。", "？", "?", "！", "!", "：", ":")) or \
                   any(h in t for h in claim_hints)
        if not is_claim:
            non_sentence.append(i + 1)
    checks.append({"check": "title_is_claim", "value": non_sentence,
                   "pass": len(non_sentence) == 0,
                   "note": "标题应以完整结论句结尾或含结论性动词"})

    # 图表编号引用是否在论文文本中找得到
    fig_refs, missing = set(), []
    for i, s in enumerate(slides):
        src = s.get("source") or {}
        loc = src.get("locator", "") if isinstance(src, dict) else ""
        m = re.search(r"Fig(?:ure)?\.?\s*(\d+)", str(loc) + " " + str(s.get("notes", "")) + " " + str(s.get("title", "")))
        if m:
            fig_refs.add("Fig." + m.group(1))
    for ref in sorted(fig_refs):
        if ref not in paper_text and re.sub(r"Fig\.", "图", ref) not in paper_text:
            missing.append(ref)
    checks.append({"check": "figure_refs_exist", "value": sorted(fig_refs),
                   "missing_in_paper": missing, "pass": not missing})

    # 证据定位符覆盖率（封面/节标题/致谢页不要求论文定位符）
    content_slides = [s for s in slides if s.get("kind") not in ("title", "section", "thankyou")]
    with_loc = sum(1 for s in content_slides
                   if (isinstance(s.get("source"), dict) and s["source"].get("locator")))
    checks.append({"check": "source_locator_coverage", "value": with_loc,
                   "total": len(content_slides), "pass": with_loc == len(content_slides)})

    return checks, problems


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["check"])
    ap.add_argument("deck")
    ap.add_argument("paper")
    ap.add_argument("--max-pages", type=int, default=None)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    with open(args.deck, "r", encoding="utf-8") as f:
        deck = json.load(f)
    paper = load_text(args.paper)
    checks, problems = check(deck, paper, args.max_pages)
    out = {"checks": checks, "problems": problems}
    print(json.dumps(out, ensure_ascii=False, indent=2) if args.json
          else json.dumps(out, ensure_ascii=False))
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
