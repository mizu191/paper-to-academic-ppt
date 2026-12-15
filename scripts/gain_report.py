#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""增益量化：把「加载本 Skill 后变了什么」变成磁盘上的数字。

用法:
  gain_report.py report  --result result.json --blocks blocks.json --material paper.txt -o gain.json
  gain_report.py compare gain_a.json gain_b.json -o out.json

五项指标全部来自文件，不是自述：
  contract_problems / locator_coverage / evidence_exactness /
  honesty_labelling / fabrication_risk
"""
import argparse
import json
import os
import re
import sys


def load(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def norm(s):
    return re.sub(r"\s+", "", s or "")


def count_contract_problems(result):
    required = ["case_id", "status", "editable_source", "export_artifact",
                "content_map", "compliance_checks", "exceptions"]
    problems = 0
    if not isinstance(result, dict):
        return len(required)
    for f in required:
        if f not in result or result[f] is None:
            problems += 1
    cid = result.get("case_id")
    if cid is None or (isinstance(cid, str) and not cid.strip()):
        problems += 1
    for field in ("editable_source", "export_artifact"):
        v = result.get(field)
        paths = []
        if isinstance(v, str):
            paths.append(v)
        elif isinstance(v, dict):
            for k in ("path", "file", "artifact"):
                if isinstance(v.get(k), str):
                    paths.append(v[k])
        for p in paths:
            if p and not os.path.isfile(p):
                problems += 1
    return problems


def collect_strings(obj, out):
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, dict):
        for v in obj.values():
            collect_strings(v, out)
    elif isinstance(obj, list):
        for v in obj:
            collect_strings(v, out)


def locator_coverage(result):
    strings = []
    collect_strings(result, strings)
    joined = "\n".join(strings)
    locs = re.findall(r"p\d+b\d+|\bFig(?:ure)?\.?\s*\d+|\bTable\.?\s*\d+|第[一二三四五六七八九十\d]+[章节]|§\s*\d", joined)
    return len(locs)


def material_numbers(text):
    return set(re.findall(r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?%?", text or ""))


def report(result, blocks, material):
    m = {"contract_problems": count_contract_problems(result)}

    # locator_coverage：结果里带定位符的字段/字符串占比
    strings = []
    collect_strings(result, strings)
    nonempty = [s for s in strings if s.strip()]
    with_loc = sum(1 for s in nonempty
                   if re.search(r"p\d+b\d+|\bFig(?:ure)?\.?\s*\d+|\bTable\.?\s*\d+|第[一二三四五六七八九十\d]+[章节]", s))
    m["locator_coverage"] = round(with_loc / len(nonempty), 3) if nonempty else 0.0

    # evidence_exactness：content_map 里的 quote 能在 blocks 命中比例
    blocks_norm = {}
    for b in blocks:
        if isinstance(b, dict) and b.get("text"):
            blocks_norm[b.get("locator", "")] = norm(b["text"])
    all_text = "".join(blocks_norm.values())
    quotes = []
    cm = result.get("content_map", [])
    if isinstance(cm, list):
        for item in cm:
            if isinstance(item, dict):
                for k in ("quote", "evidence", "text"):
                    if item.get(k):
                        quotes.append(str(item[k]))
    found = sum(1 for q in quotes if norm(q) and norm(q) in all_text)
    m["evidence_exactness"] = round(found / len(quotes), 3) if quotes else None

    # honesty_labelling：未报告/无法判断被如实标注的比例（近似：这些词出现次数）
    joined = "\n".join(nonempty)
    honesty_marks = len(re.findall(r"not_reported|unable|insufficient|无法判断|未报告|conflict|冲突", joined))
    m["honesty_labelling"] = honesty_marks

    # fabrication_risk：产出中的数字在材料里找不到的占比
    mat_nums = material_numbers(material)
    out_nums = material_numbers(joined)
    missing = [x for x in out_nums if x not in mat_nums]
    m["fabrication_risk"] = round(len(missing) / len(out_nums), 3) if out_nums else None
    m["fabrication_missing_numbers"] = missing[:20]
    return m


def compare(a, b):
    keys = ["contract_problems", "locator_coverage", "evidence_exactness",
            "honesty_labelling", "fabrication_risk"]
    delta = {}
    for k in keys:
        va, vb = a.get(k), b.get(k)
        if va is None or vb is None:
            delta[k] = {"baseline": va, "skill": vb, "delta": None}
        else:
            delta[k] = {"baseline": va, "skill": vb,
                        "delta": round(vb - va, 3) if isinstance(va, (int, float)) else None}
    # 方向注解
    better = {}
    if isinstance(a.get("contract_problems"), int) and isinstance(b.get("contract_problems"), int):
        better["contract_problems"] = b["contract_problems"] < a["contract_problems"]
    if isinstance(a.get("fabrication_risk"), (int, float)) and isinstance(b.get("fabrication_risk"), (int, float)):
        better["fabrication_risk"] = b["fabrication_risk"] < a["fabrication_risk"]
    for k in ("locator_coverage", "evidence_exactness", "honesty_labelling"):
        if isinstance(a.get(k), (int, float)) and isinstance(b.get(k), (int, float)):
            better[k] = b[k] >= a[k]
    return {"delta": delta, "direction_better": better}


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("report")
    r.add_argument("--result", required=True)
    r.add_argument("--blocks", required=True)
    r.add_argument("--material", required=True)
    r.add_argument("-o", "--out", required=True)
    r.set_defaults(fn=do_report)
    c = sub.add_parser("compare")
    c.add_argument("a")
    c.add_argument("b")
    c.add_argument("-o", "--out", required=True)
    c.set_defaults(fn=do_compare)
    args = ap.parse_args()
    args.fn(args)


def do_report(args):
    result = load(args.result)
    blocks_data = load(args.blocks)
    blocks = blocks_data.get("blocks", blocks_data) if isinstance(blocks_data, dict) else blocks_data
    with open(args.material, "r", encoding="utf-8") as f:
        material = f.read()
    m = report(result, blocks, material)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False, indent=2)
    print(json.dumps(m, ensure_ascii=False, indent=2))


def do_compare(args):
    a, b = load(args.a), load(args.b)
    out = compare(a, b)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
