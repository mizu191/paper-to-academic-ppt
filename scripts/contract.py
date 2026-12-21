#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""结果契约校验器：按案例契约（或默认 artifact 契约）校验 result.json。

用法:
  contract.py check  <result.json> [--case /input/case.json] [--schema schema.json] [--normalize] [--json]
  contract.py stub   --out result.json [--case /input/case.json] [--schema schema.json]

纯 Python 标准库实现，Python 3.10+。退出码：0=无 problems，1=有 problems 或参数错误。
"""
import argparse
import json
import os
import sys

# 默认 artifact 契约：case_id + 状态 + 可编辑源 + 导出件 + 内容映射 + 合规检查 + 异常。
DEFAULT_REQUIRED = [
    "case_id", "status", "editable_source", "export_artifact",
    "content_map", "compliance_checks", "exceptions",
]
DEFAULT_OPTIONAL = ["uncertainties", "change_log", "limitations", "metadata"]
DEFAULT_STATUS_ENUM = ["ok", "partial", "unable", "input_error"]

# 状态同义词 → 规范值（契约枚举优先，见 resolve_status）。
STATUS_ALIASES = {
    "answered": "ok", "success": "ok", "succeeded": "ok", "complete": "ok",
    "completed": "ok", "成功": "ok", "通过": "ok",
    "partial": "partial", "部分完成": "partial", "partially": "partial",
    "insufficient_evidence": "unable", "unable": "unable", "无法判断": "unable",
    "unknown": "unable", "not_reported": "unable", "uncertain": "unable",
    "input_error": "input_error", "refused": "input_error", "拒答": "input_error",
    "error": "input_error",
}


def load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _walk(d, key, depth=0):
    """在嵌套 dict 里递归找第一个非 None 的 key 值。"""
    if depth > 6 or not isinstance(d, dict):
        return None
    if key in d and d[key] is not None:
        return d[key]
    for v in d.values():
        if isinstance(v, dict):
            r = _walk(v, key, depth + 1)
            if r is not None:
                return r
        elif isinstance(v, list):
            for item in v:
                r = _walk(item, key, depth + 1)
                if r is not None:
                    return r
    return None


def load_contract(case_path, schema_path):
    """从 case.json / schema.json 提取契约。返回 (required_fields, status_enum, notes)。

    case.json 中 output_contract 可能出现在多个键下，做保守搜索。
    """
    required = list(DEFAULT_REQUIRED)
    status_enum = list(DEFAULT_STATUS_ENUM)
    notes = []
    if schema_path and os.path.isfile(schema_path):
        try:
            spec = load_json(schema_path)
            if isinstance(spec, dict):
                if isinstance(spec.get("required"), list):
                    required = list(spec["required"])
                if isinstance(spec.get("status_enum"), list):
                    status_enum = list(spec["status_enum"])
                notes.append("schema: %s" % schema_path)
        except Exception as e:  # noqa: BLE001
            notes.append("schema unreadable: %s" % e)
    if case_path and os.path.isfile(case_path):
        try:
            case = load_json(case_path)
            oc = None
            for key in ("output_contract", "output_contract_fields", "outputs",
                        "output", "result_contract", "artifact_contract",
                        "contract", "task_spec"):
                v = _walk(case, key)
                if isinstance(v, (dict, list)):
                    oc = v
                    break
            if isinstance(oc, dict):
                if isinstance(oc.get("required"), list):
                    required = list(oc["required"])
                if isinstance(oc.get("fields"), list):
                    required = list(oc["fields"])
                if isinstance(oc.get("status_enum"), list):
                    status_enum = list(oc["status_enum"])
                if isinstance(oc.get("enum"), list):
                    status_enum = list(oc["enum"])
                notes.append("contract: case.json output_contract")
            elif isinstance(oc, list):
                # 可能直接是字段名列表
                strs = [x for x in oc if isinstance(x, str)]
                if strs:
                    required = strs
                    notes.append("contract: case.json field list")
        except Exception as e:  # noqa: BLE001
            notes.append("case unreadable: %s" % e)
    return required, status_enum, notes


def resolve_status(status, status_enum):
    """把状态归一到契约枚举。"""
    if status is None:
        return None
    if status in status_enum:
        return status
    alias = STATUS_ALIASES.get(str(status).lower())
    if alias and alias in status_enum:
        return alias
    # 输入是规范值、契约使用同义枚举时，映射到契约值。
    canonical = alias or (str(status).lower() if str(status).lower() in
                          {"ok", "partial", "unable", "input_error"} else None)
    if canonical:
        for option in status_enum:
            if STATUS_ALIASES.get(str(option).lower()) == canonical:
                return option
    # 契约枚举没匹配到就保留原值（由校验报 problem）
    return status


def find_case_id(case_path):
    if not case_path or not os.path.isfile(case_path):
        return None
    try:
        case = load_json(case_path)
        for key in ("case_id", "caseId", "case-id"):
            value = _walk(case, key)
            if value is not None:
                return value
        return case.get("id") if isinstance(case, dict) else None
    except Exception:  # noqa: BLE001
        return None


def _collect_paths(value, key=None):
    paths = []
    path_keys = {"path", "file", "artifact", "pdf", "png", "preview", "previews", "files"}
    if isinstance(value, str) and (key in path_keys or key is None):
        paths.append(value)
    elif isinstance(value, dict):
        for k, v in value.items():
            if k in path_keys or isinstance(v, (dict, list)):
                paths.extend(_collect_paths(v, k))
    elif isinstance(value, list):
        for item in value:
            paths.extend(_collect_paths(item, key))
    return [p for p in paths if p]


def check_result(result, required, status_enum, base_dir=None, expected_case_id=None):
    problems, notes = [], []
    base_dir = base_dir or os.getcwd()

    # 顶层是对象
    if not isinstance(result, dict):
        problems.append("result 顶层必须是对象")
        return problems, notes

    for f in required:
        if f not in result:
            problems.append("缺少必需字段: %s" % f)
        elif result[f] is None:
            problems.append("字段为空: %s" % f)

    # case_id
    cid = result.get("case_id")
    if not isinstance(cid, str) or not cid.strip():
        problems.append("case_id 必须为非空字符串且逐字来自案例")
    elif expected_case_id is not None and cid != str(expected_case_id):
        problems.append("case_id 与案例不一致：%r != %r" % (cid, expected_case_id))

    # status
    st = result.get("status")
    norm = resolve_status(st, status_enum) if st is not None else None
    if st is not None and status_enum and norm not in status_enum:
        problems.append("status=%r 不在契约枚举 %s" % (st, status_enum))

    # editable_source / export_artifact：引用文件要真实存在，空对象不算产物
    artifact_paths = {}
    for field in ("editable_source", "export_artifact"):
        v = result.get(field)
        if v is None:
            continue
        paths = _collect_paths(v)
        artifact_paths[field] = paths
        if not paths:
            if field == "export_artifact" and norm != "ok":
                notes.append("export_artifact 暂无文件；partial/input_error 必须在 exceptions 说明渲染限制")
                if not result.get("exceptions"):
                    problems.append("非 ok 结果缺少导出件且未记录 exceptions")
            else:
                problems.append("%s 未给出可核验文件路径" % field)
        for p in paths:
            resolved = p if os.path.isabs(p) else os.path.join(base_dir, p)
            if not os.path.isfile(resolved) or os.path.getsize(resolved) == 0:
                problems.append("%s 引用的文件不存在或为空: %s" % (field, p))

    if norm == "ok":
        source_paths = artifact_paths.get("editable_source", [])
        export_paths = artifact_paths.get("export_artifact", [])
        if source_paths and not any(p.lower().endswith(".pptx") for p in source_paths):
            problems.append("status=ok 但 editable_source 不含可编辑 PPTX")
        if export_paths and not any(p.lower().endswith((".pdf", ".png", ".jpg", ".jpeg"))
                                    for p in export_paths):
            problems.append("status=ok 但 export_artifact 不含真实 PDF/PNG 导出件")
        if not result.get("content_map"):
            problems.append("status=ok 但 content_map 为空")
        if result.get("exceptions"):
            problems.append("status=ok 与 exceptions 并存；关键失败应降为 partial")

    # content_map：非空时每项要有定位信息
    cm = result.get("content_map")
    if isinstance(cm, list) and cm:
        for i, item in enumerate(cm):
            if isinstance(item, dict):
                has_loc = any(k in item for k in ("locator", "source", "src", "loc"))
                if not has_loc:
                    notes.append("content_map[%d] 缺少定位符字段" % i)
    elif cm in (None, [], {}):
        notes.append("content_map 为空：完整性降级（若 partial 需在 exceptions 说明）")

    # compliance_checks：非空时每项要有实测值，不要只有「符合要求」
    cc = result.get("compliance_checks")
    if isinstance(cc, list) and cc:
        for i, item in enumerate(cc):
            if isinstance(item, dict):
                has_measure = any(k in item for k in ("value", "measured", "actual", "result"))
                if not has_measure:
                    notes.append("compliance_checks[%d] 缺实测值（应写数字而非‘符合要求’）" % i)

    return problems, notes


def normalize(result, required, status_enum):
    """补缺失字段、归一状态、稳定输出。"""
    for f in required:
        result.setdefault(f, None)
    for f in DEFAULT_OPTIONAL:
        result.setdefault(f, [] if f in ("uncertainties", "change_log", "exceptions", "limitations") else None)
    st = result.get("status")
    if st is not None and status_enum:
        result["status"] = resolve_status(st, status_enum)
    return result


def cmd_check(args):
    result = load_json(args.result)
    required, status_enum, notes = load_contract(args.case, args.schema)
    problems, cnotes = check_result(
        result, required, status_enum, base_dir=os.path.dirname(os.path.abspath(args.result)),
        expected_case_id=find_case_id(args.case))
    notes += cnotes
    if args.normalize:
        result = normalize(result, required, status_enum)
        with open(args.result, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
            f.write("\n")
        notes.append("已按契约规范化写回 %s" % args.result)
    out = {"problems": problems, "notes": notes,
           "required": required, "status_enum": status_enum}
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print("required: %s" % ", ".join(required))
        print("status_enum: %s" % ", ".join(status_enum))
        if problems:
            print("PROBLEMS:")
            for p in problems:
                print("  - " + p)
        else:
            print("OK: 无 problems")
        if notes:
            print("NOTES:")
            for n in notes:
                print("  - " + n)
    return 1 if problems else 0


def cmd_stub(args):
    required, status_enum, notes = load_contract(args.case, args.schema)
    stub = {f: None for f in required}
    stub.update({
        "case_id": find_case_id(args.case) or "",
        "status": "partial" if "partial" in status_enum else (status_enum[0] if status_enum else "partial"),
        "editable_source": None,
        "export_artifact": None,
        "content_map": [],
        "compliance_checks": [],
        "exceptions": [],
        "uncertainties": [],
        "change_log": [],
    })
    stub = normalize(stub, required, status_enum)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(stub, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print("stub 已写入 %s (required=%s)" % (args.out, ", ".join(required)))
    return 0


def main():
    ap = argparse.ArgumentParser(description="result.json 契约校验器")
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("check", help="校验 result.json")
    c.add_argument("result")
    c.add_argument("--case", default="/input/case.json")
    c.add_argument("--schema", default=None)
    c.add_argument("--normalize", action="store_true")
    c.add_argument("--json", action="store_true")
    c.set_defaults(fn=cmd_check)

    s = sub.add_parser("stub", help="生成空契约模板")
    s.add_argument("--out", required=True)
    s.add_argument("--case", default="/input/case.json")
    s.add_argument("--schema", default=None)
    s.set_defaults(fn=cmd_stub)

    args = ap.parse_args()
    sys.exit(args.fn(args))


if __name__ == "__main__":
    main()
