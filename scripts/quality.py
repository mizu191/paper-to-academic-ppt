#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""deck 级合规检查：硬约束进入 problems，文体建议进入 warnings。

用法:
  quality.py check <deck.json> <paper.txt> [--blocks blocks.json]
                   [--max-pages N] [--slide-count N] [--json] [--out quality.json]
"""
import argparse
import json
import os
import re
import sys
import zipfile

OPTIONAL_KINDS = {"title", "section", "thankyou"}


def load_text(path):
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def count_words(s):
    zh = len(re.findall(r"[\u4e00-\u9fff]", s or ""))
    en = len(re.findall(r"[A-Za-z0-9]+(?:[._-][A-Za-z0-9]+)*", s or ""))
    return zh + en


def _slides(deck):
    return deck.get("slides", []) if isinstance(deck, dict) else deck


def _images(spec):
    items = []
    if isinstance(spec.get("image"), dict):
        items.append(spec["image"])
    if isinstance(spec.get("images"), list):
        items.extend(x for x in spec["images"] if isinstance(x, dict))
    return items


def _ref_pattern(kind, number):
    if kind == "figure":
        return re.compile(r"(?:Fig(?:ure)?\.?\s*|图\s*)0*%s(?!\d)" % re.escape(number), re.I)
    return re.compile(r"(?:Table\.?\s*|表\s*)0*%s(?!\d)" % re.escape(number), re.I)


def _all_refs(spec):
    text = " ".join([str(spec.get("title", "")), " ".join(spec.get("bullets", []) or []),
                     str(spec.get("notes", "")), json.dumps(spec.get("source", {}), ensure_ascii=False)])
    figs = re.findall(r"(?:Fig(?:ure)?\.?\s*|图\s*)(\d+)", text, re.I)
    tabs = re.findall(r"(?:Table\.?\s*|表\s*)(\d+)", text, re.I)
    return set(figs), set(tabs)


def check(deck, paper_text, max_pages=None, slide_count=None, blocks=None):
    slides = _slides(deck)
    checks, problems, warnings = [], [], []
    if not isinstance(slides, list) or not slides:
        return [], ["deck.slides 必须是非空数组"], warnings
    ids = [s.get("id") for s in slides]
    if len(ids) != len(set(ids)):
        problems.append("slide id 必须唯一")
    meta = deck.get("meta", {}) if isinstance(deck, dict) else {}
    exact = slide_count if slide_count is not None else meta.get("slide_count")
    maximum = max_pages if max_pages is not None else meta.get("max_pages")
    n = len(slides)
    if any(s.get("op") for s in slides):
        start_path = meta.get("starting_deck")
        original = 0
        if start_path and os.path.isfile(start_path):
            try:
                with zipfile.ZipFile(start_path) as z:
                    original = len([x for x in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", x)])
            except Exception as e:  # noqa: BLE001
                warnings.append("起始 deck 页数读取失败: %s" % e)
        if not original:
            targets = [int(s.get("target", i + 1)) for i, s in enumerate(slides)
                       if s.get("op") in {"keep", "edit", "replace", "delete"}]
            original = max(targets) if targets else 0
            warnings.append("未提供可读取的 meta.starting_deck；页数按 target 推定，最终以 build --check 为准")
        deleted = len({int(s.get("target", i + 1)) for i, s in enumerate(slides) if s.get("op") == "delete"})
        inserted = sum(s.get("op") in {"insert", "new"} for s in slides)
        n = max(0, original - deleted + inserted)
    checks.append({"check": "page_count", "value": n, "exact": exact, "max": maximum,
                   "pass": (exact is None or n == int(exact)) and (maximum is None or n <= int(maximum))})
    if exact is not None and n != int(exact):
        problems.append("页数 %d != 固定页数 %d" % (n, int(exact)))
    if maximum is not None and n > int(maximum):
        problems.append("页数 %d 超上限 %d" % (n, int(maximum)))

    per_slide, non_claim = [], []
    for i, spec in enumerate(slides):
        if spec.get("op") == "delete":
            continue
        title = str(spec.get("title", ""))
        bullets = [str(x) for x in spec.get("bullets", []) or []]
        tc, bc = count_words(title), count_words(" ".join(bullets))
        per_slide.append({"slide": i + 1, "id": spec.get("id"), "title_chars": tc,
                          "body_chars": bc, "total": tc + bc, "bullets": len(bullets)})
        if len(bullets) > 5:
            problems.append("%s: bullets 超过 5 条" % spec.get("id"))
        if spec.get("kind", "content") not in OPTIONAL_KINDS and not title.endswith((".", "。", "？", "?", "！", "!")):
            non_claim.append(i + 1)
        for item in _images(spec):
            path = item.get("path")
            if not path or not os.path.isfile(path) or os.path.getsize(path) == 0:
                problems.append("%s: 图片不存在或为空: %s" % (spec.get("id"), path))
        table = spec.get("table")
        if isinstance(table, dict):
            headers = table.get("headers", [])
            if not headers:
                problems.append("%s: 表格缺 headers" % spec.get("id"))
            for r, row in enumerate(table.get("rows", []), 1):
                if len(row) != len(headers):
                    problems.append("%s: 表格第%d行与表头列数不一致" % (spec.get("id"), r))
            if len(table.get("rows", [])) > 8:
                warnings.append("%s: 大表格应拆页或提炼" % spec.get("id"))
    checks.append({"check": "per_slide_char_count", "value": per_slide,
                   "pass": all(x["total"] <= 300 for x in per_slide)})
    checks.append({"check": "title_is_claim", "value": non_claim, "pass": not non_claim})
    if non_claim:
        warnings.append("标题未以完整结论句标点结尾的页：%s（需人工复核，不作硬失败）" % non_claim)

    # 每页证据与讲稿：keep 页由起始 deck 保留，不强制重写。
    content = [(i, s) for i, s in enumerate(slides)
               if s.get("kind", "content") not in OPTIONAL_KINDS and s.get("op") not in {"keep", "delete"}]
    with_locator = 0
    block_locs = {b.get("locator") for b in (blocks or []) if isinstance(b, dict)}
    for i, spec in content:
        sid = spec.get("id", "s%d" % (i + 1))
        source = spec.get("source") if isinstance(spec.get("source"), dict) else {}
        loc = source.get("locator")
        if loc:
            with_locator += 1
            if block_locs and re.fullmatch(r"p\d+b\d+", str(loc)) and loc not in block_locs:
                problems.append("%s: 定位符 %s 不在 blocks.json" % (sid, loc))
        else:
            problems.append("%s: 内容页缺 source.locator" % sid)
        notes = str(spec.get("notes", "")).strip()
        if not notes:
            problems.append("%s: 内容页缺讲稿备注" % sid)
        else:
            bullet_text = re.sub(r"\s+", "", "".join(spec.get("bullets", []) or []))
            if bullet_text and re.sub(r"\s+", "", notes) == bullet_text:
                warnings.append("%s: 备注复述 bullets，应补过渡/强调/限制" % sid)
    checks.append({"check": "source_locator_coverage", "value": with_locator,
                   "total": len(content), "pass": with_locator == len(content)})
    checks.append({"check": "speaker_notes", "value": sum(bool(str(s.get("notes", "")).strip()) for _, s in content),
                   "total": len(content)})

    # 全部 Fig/Table 引用，而非每页第一个。
    missing = []
    for i, spec in enumerate(slides):
        if spec.get("op") == "delete":
            continue
        figs, tabs = _all_refs(spec)
        for number in sorted(figs):
            if not _ref_pattern("figure", number).search(paper_text):
                missing.append("%s:Fig.%s" % (spec.get("id"), number))
        for number in sorted(tabs):
            if not _ref_pattern("table", number).search(paper_text):
                missing.append("%s:Table.%s" % (spec.get("id"), number))
    checks.append({"check": "figure_table_refs_exist", "missing_in_paper": missing,
                   "pass": not missing})
    if missing:
        problems.append("图表编号未在论文文本中找到: %s" % ", ".join(missing))

    duration = meta.get("duration_min")
    seconds = [s.get("seconds") for s in slides if s.get("op") != "delete"]
    if duration:
        if all(isinstance(x, (int, float)) for x in seconds):
            total = sum(seconds)
            checks.append({"check": "talk_duration_seconds", "value": total,
                           "target": float(duration) * 60,
                           "pass": abs(total - float(duration) * 60) <= float(duration) * 6})
            if abs(total - float(duration) * 60) > float(duration) * 6:
                problems.append("讲稿时长合计 %.0fs 与目标 %.0fs 偏差超过10%%" % (total, float(duration) * 60))
        else:
            warnings.append("已给固定时长但未为每页分配 seconds，无法核验总时长")
    return checks, problems, warnings


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["check"])
    ap.add_argument("deck")
    ap.add_argument("paper")
    ap.add_argument("--blocks", default=None)
    ap.add_argument("--max-pages", type=int, default=None)
    ap.add_argument("--slide-count", type=int, default=None)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    problems = []
    try:
        with open(args.deck, "r", encoding="utf-8") as f:
            deck = json.load(f)
        paper = load_text(args.paper)
    except Exception as e:  # noqa: BLE001
        out = {"checks": [], "problems": ["输入读取失败: %s" % e], "warnings": []}
        print(json.dumps(out, ensure_ascii=False, indent=2))
        sys.exit(1)
    blocks = None
    if args.blocks:
        try:
            data = load_text(args.blocks)
            parsed = json.loads(data)
            blocks = parsed.get("blocks", parsed) if isinstance(parsed, dict) else parsed
        except Exception as e:  # noqa: BLE001
            problems.append("blocks 读取失败: %s" % e)
    checks, found, warnings = check(deck, paper, args.max_pages, args.slide_count, blocks)
    problems.extend(found)
    out = {"checks": checks, "problems": problems, "warnings": warnings, "ok": not problems}
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
