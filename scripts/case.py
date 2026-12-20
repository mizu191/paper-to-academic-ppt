#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""案例契约读取器：从 /input/case.json 稳健抽取 case_id、output_contract、材料/模板/约束。

用法:
  case.py read  [case.json]            # 打印结构化契约摘要
  case.py stub  [case.json] -o result.json   # 按契约生成 result.json 空模板
  case.py list  [case.json]            # 列出材料文件路径

case.json 结构未知时递归搜索；找不到就如实报缺，绝不猜。
"""
import argparse
import json
import os
import sys

DEFAULT_FIELDS = ["case_id", "status", "editable_source", "export_artifact",
                  "content_map", "compliance_checks", "exceptions"]
DEFAULT_ENUM = ["ok", "partial", "unable", "input_error"]


def _walk(obj, pred, depth=0, path=""):
    """递归查找满足 pred 的 (value, path)。"""
    hits = []
    if depth > 8 or obj is None:
        return hits
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = path + "/" + str(k)
            if pred(k, v, p):
                hits.append((v, p))
            hits.extend(_walk(v, pred, depth + 1, p))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            p = path + "/" + str(i)
            hits.extend(_walk(v, pred, depth + 1, p))
    return hits


def find_by_key(obj, *names):
    """找第一个 key 名命中 names 的非空值。"""
    def pred(k, v, p):
        return k in names and v is not None
    for v, p in _walk(obj, pred):
        return v, p
    return None, None


def find_case_id(obj):
    # 优先常见键名
    for key in ("case_id", "caseId", "case-id"):
        v, p = find_by_key(obj, key)
        if v is not None:
            return v
    # 顶层 id
    if isinstance(obj, dict) and obj.get("id"):
        return obj["id"]
    return None


def find_output_contract(obj):
    """返回 (fields, enum, raw)。fields 为必需字段名列表。"""
    for key in ("output_contract", "output_contract_fields", "output_schema",
                "outputs_schema", "result_contract", "artifact_contract", "contract"):
        v, p = find_by_key(obj, key)
        if v is None:
            continue
        if isinstance(v, dict):
            fields = v.get("required") or v.get("fields") or v.get("output_fields")
            enum = v.get("status_enum") or v.get("enum") or v.get("status")
            if isinstance(fields, list) and all(isinstance(x, str) for x in fields):
                return fields, enum if isinstance(enum, list) else DEFAULT_ENUM, v
        elif isinstance(v, list) and all(isinstance(x, str) for x in v):
            return v, DEFAULT_ENUM, v
    return list(DEFAULT_FIELDS), list(DEFAULT_ENUM), None


def find_paths(obj):
    """找所有形如路径的字符串值（含 / 或 .pdf/.pptx 等）。"""
    import re
    paths = []
    def pred(k, v, p):
        if not isinstance(v, str):
            return False
        low = v.lower()
        return ("/" in v or "\\" in v) and any(
            low.endswith(e) for e in (".pdf", ".pptx", ".potx", ".docx", ".txt",
                                      ".md", ".json", ".png", ".jpg", ".jpeg", ".svg"))
    for v, p in _walk(obj, pred):
        if v not in paths:
            paths.append(v)
    return paths


def find_constraint(obj, *names):
    v, p = find_by_key(obj, *names)
    return v


def read_contract(case_path):
    out = {"case_path": case_path, "case_id": None, "fields": None,
           "status_enum": None, "materials": [], "template": None,
           "audience": None, "duration_min": None, "page_limit": None,
           "language": None, "notes": []}
    if not os.path.isfile(case_path):
        out["notes"].append("NO case.json at %s" % case_path)
        return out
    try:
        with open(case_path, "r", encoding="utf-8") as f:
            obj = json.load(f)
    except Exception as e:  # noqa: BLE001
        out["notes"].append("case.json unreadable: %s" % e)
        return out

    out["case_id"] = find_case_id(obj)
    out["fields"], out["status_enum"], out["_raw_contract"] = find_output_contract(obj)
    if out["_raw_contract"] is None:
        out["notes"].append("未找到 output_contract，使用默认字段集")

    # 材料路径
    for p in find_paths(obj):
        if p.lower().endswith((".pptx", ".potx")):
            if out["template"] is None:
                out["template"] = p
        elif p.lower().endswith(".pdf"):
            out["materials"].append(p)
        else:
            out["materials"].append(p)

    # 约束
    out["audience"] = find_constraint(obj, "audience", "听众", "scenario", "场景")
    out["duration_min"] = find_constraint(obj, "duration_min", "duration", "时长", "minutes", "时间")
    out["page_limit"] = find_constraint(obj, "page_limit", "max_pages", "页数上限", "max_slides", "page_count")
    out["language"] = find_constraint(obj, "language", "lang", "语言")

    if out["case_id"] is None:
        out["notes"].append("case_id 缺失：应报 input_error，勿自造")
    return out


def summarize(c):
    lines = []
    lines.append("case_path: %s" % c["case_path"])
    lines.append("case_id: %s" % (c["case_id"] if c["case_id"] else "<MISSING>"))
    lines.append("output_contract fields: %s" % ", ".join(c["fields"]))
    lines.append("status_enum: %s" % ", ".join(c["status_enum"]))
    lines.append("materials: %s" % (", ".join(c["materials"]) if c["materials"] else "<none listed>"))
    lines.append("template: %s" % (c["template"] or "<none>"))
    lines.append("audience: %s" % c["audience"])
    lines.append("duration_min: %s" % c["duration_min"])
    lines.append("page_limit: %s" % c["page_limit"])
    lines.append("language: %s" % c["language"])
    for n in c["notes"]:
        lines.append("NOTE: %s" % n)
    return "\n".join(lines)


def make_stub(c):
    stub = {f: None for f in c["fields"]}
    stub["case_id"] = c["case_id"] if c["case_id"] else ""
    stub["status"] = c["status_enum"][0] if c["status_enum"] else "partial"
    # 常用复合结构兜底
    if "editable_source" in c["fields"]:
        stub["editable_source"] = {"path": None, "format": None, "notes": None}
    if "export_artifact" in c["fields"]:
        stub["export_artifact"] = {"path": None, "size": None, "dpi": None, "engine": None}
    if "content_map" in c["fields"]:
        stub["content_map"] = []
    if "compliance_checks" in c["fields"]:
        stub["compliance_checks"] = []
    if "exceptions" in c["fields"]:
        stub["exceptions"] = []
    if "uncertainties" in c["fields"]:
        stub["uncertainties"] = []
    if "change_log" in c["fields"]:
        stub["change_log"] = []
    return stub


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("read")
    r.add_argument("case", nargs="?", default="/input/case.json")
    r.add_argument("--json", action="store_true")
    r.set_defaults(fn=do_read)
    s = sub.add_parser("stub")
    s.add_argument("case", nargs="?", default="/input/case.json")
    s.add_argument("-o", "--out", required=True)
    s.set_defaults(fn=do_stub)
    l = sub.add_parser("list")
    l.add_argument("case", nargs="?", default="/input/case.json")
    l.set_defaults(fn=do_list)
    args = ap.parse_args()
    args.fn(args)


def do_read(args):
    c = read_contract(args.case)
    if args.json:
        print(json.dumps({k: v for k, v in c.items() if not k.startswith("_")},
                         ensure_ascii=False, indent=2))
    else:
        print(summarize(c))


def do_stub(args):
    c = read_contract(args.case)
    stub = make_stub(c)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(stub, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print("stub written to %s (fields=%s)" % (args.out, ", ".join(c["fields"])))


def do_list(args):
    c = read_contract(args.case)
    for m in c["materials"]:
        print(m)
    if c["template"]:
        print(c["template"])


if __name__ == "__main__":
    main()
