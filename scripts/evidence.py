#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""证据核验：确认每段引语真的出现在材料里（逐字命中）。

用法:
  evidence.py verify <blocks.json> <quotes.json> [--out report.json] [--json]

quotes.json 形如:
  [{"id":"q1","quote":"...","note":"..."}]
或含 locator 提示:
  [{"id":"q1","quote":"...","locator":"p3b2"}]

输出每条 found/locator 或 not_found；命中按规范化（去空白）子串匹配。
"""
import argparse
import json
import re
import sys


def norm(s):
    return re.sub(r"\s+", "", s or "")


def load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def verify(blocks, quotes):
    report = []
    # 预建索引：locator -> 规范化文本
    idx = {}
    for b in blocks:
        if isinstance(b, dict) and b.get("text"):
            idx[b.get("locator", "")] = norm(b["text"])
    all_text = "".join(idx.values())

    for q in quotes:
        if not isinstance(q, dict):
            continue
        qid = q.get("id", "?")
        quote = q.get("quote") or q.get("text") or ""
        nq = norm(quote)
        entry = {"id": qid, "quote": quote[:120]}
        if not nq:
            entry["status"] = "empty_quote"
            report.append(entry)
            continue
        # 指定 locator 时必须在该定位符命中；其他位置命中只能作为诊断。
        loc = q.get("locator")
        hit_loc = None
        other_loc = None
        if loc:
            if loc not in idx:
                entry["status"] = "locator_not_found"
                entry["locator"] = loc
                report.append(entry)
                continue
            if nq in idx[loc]:
                hit_loc = loc
            else:
                other_loc = next((l for l, t in idx.items() if nq in t), None)
                entry["status"] = "locator_mismatch"
                entry["locator"] = loc
                if other_loc:
                    entry["other_locator"] = other_loc
                report.append(entry)
                continue
        else:
            hit_loc = next((l for l, t in idx.items() if nq in t), None)
        if hit_loc:
            entry["status"] = "found"
            entry["locator"] = hit_loc
        else:
            entry["status"] = "not_found"
            # 给出最接近候选（帮助改引语）
            best, best_score = None, -1
            for l, t in idx.items():
                # 最长公共子串近似
                score = lcs_len(nq, t)
                if score > best_score:
                    best, best_score = l, score
            if best:
                entry["best_candidate_locator"] = best
                entry["best_candidate_score"] = best_score
        report.append(entry)
    return report


def lcs_len(a, b):
    if not a or not b:
        return 0
    prev = [0] * (len(b) + 1)
    best = 0
    for i in range(1, len(a) + 1):
        cur = [0] * (len(b) + 1)
        for j in range(1, len(b) + 1):
            if a[i - 1] == b[j - 1]:
                cur[j] = prev[j - 1] + 1
                best = max(best, cur[j])
        prev = cur
    return best


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["verify"])
    ap.add_argument("blocks")
    ap.add_argument("quotes")
    ap.add_argument("--out", default=None)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    try:
        blocks_data = load_json(args.blocks)
        quotes = load_json(args.quotes)
    except Exception as e:  # noqa: BLE001
        print("读取失败: %s" % e, file=sys.stderr)
        sys.exit(1)

    blocks = blocks_data.get("blocks", blocks_data) if isinstance(blocks_data, dict) else blocks_data
    if isinstance(quotes, dict):
        quotes = quotes.get("quotes", quotes)

    report = verify(blocks, quotes)
    found = sum(1 for r in report if r["status"] == "found")
    total = len(report)
    summary = {"total": total, "found": found,
               "exactness": round(found / total, 3) if total else None}
    out = {"summary": summary, "items": report}
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
    print(json.dumps(out, ensure_ascii=False, indent=2) if args.json
          else "found %d/%d" % (found, total))
    sys.exit(0 if total > 0 and found == total else 1)


if __name__ == "__main__":
    main()
