#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""案例级结果记录器：先落盘诚实 partial，再原子汇总真实产物。

用法:
  run_case.py init --case /input/case.json --outdir /app/output --workdir /app/work
  run_case.py finalize --case /input/case.json --deck /app/work/deck.json --pptx /app/output/deck.pptx
      --build-report build.json --render-report render.json [--quality-report q.json]
      [--evidence-report e.json] --outdir /app/output --workdir /app/work
  run_case.py fail --case /input/case.json --outdir /app/output --workdir /app/work
      --stage build --message "具体失败"

不执行模型调用，不伪造科学内容；content_map 直接来自 deck.json。
"""
import argparse
import datetime
import hashlib
import json
import os
import platform
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import contract  # noqa: E402
import deck as deck_mod  # noqa: E402


def _now():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()


def _load(path, default=None):
    if not path:
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _write_atomic(result, outdir, workdir):
    os.makedirs(outdir, exist_ok=True)
    os.makedirs(workdir, exist_ok=True)
    target = os.path.join(outdir, "result.json")
    if os.path.isfile(target):
        previous = os.path.join(workdir, "result.prev.json")
        with open(target, "r", encoding="utf-8") as f:
            old = f.read()
        with open(previous, "w", encoding="utf-8") as f:
            f.write(old)
    tmp = os.path.join(outdir, ".result.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, target)
    mirror_dir = "/app/outputs"
    if os.path.isdir(mirror_dir) and os.path.abspath(outdir) != os.path.abspath(mirror_dir):
        with open(os.path.join(mirror_dir, "result.json"), "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
            f.write("\n")
    return target


def _status_for(enum, canonical):
    if canonical in enum:
        return canonical
    for option in enum:
        if contract.STATUS_ALIASES.get(str(option).lower()) == canonical:
            return option
    return canonical


def _base(case_path):
    required, enum, notes = contract.load_contract(case_path, None)
    case_id = contract.find_case_id(case_path)
    result = {field: None for field in required}
    result.update({"case_id": case_id or "",
                   "status": _status_for(enum, "input_error" if not case_id else "partial"),
                   "editable_source": None,
                   "export_artifact": {"files": [], "office_verified": False},
                   "content_map": [], "compliance_checks": [], "exceptions": [],
                   "uncertainties": [], "change_log": [], "limitations": []})
    if not case_id:
        result["exceptions"].append({"stage": "contract", "detail": "case_id 缺失，未猜测"})
    result["limitations"].extend(notes)
    return result


def _existing_or_base(case_path, outdir):
    path = os.path.join(outdir, "result.json")
    if os.path.isfile(path):
        try:
            return _load(path)
        except Exception:  # noqa: BLE001
            pass
    return _base(case_path)


def _append_log(result, stage, detail):
    result.setdefault("change_log", []).append({"at": _now(), "stage": stage, "detail": detail})


def do_init(args):
    result = _existing_or_base(args.case, args.outdir)
    _append_log(result, "init", "已读取案例契约；尚未声称完成")
    path = _write_atomic(result, args.outdir, args.workdir)
    print(json.dumps({"ok": True, "result": path, "status": result["status"],
                      "case_id": result["case_id"]}, ensure_ascii=False))


def do_fail(args):
    result = _existing_or_base(args.case, args.outdir)
    _, enum, _ = contract.load_contract(args.case, None)
    result["status"] = _status_for(enum, "partial" if result.get("case_id") else "input_error")
    result.setdefault("exceptions", []).append({"stage": args.stage, "detail": args.message})
    _append_log(result, args.stage, args.message)
    path = _write_atomic(result, args.outdir, args.workdir)
    print(json.dumps({"ok": False, "result": path, "status": result["status"]}, ensure_ascii=False))
    sys.exit(1)


def do_finalize(args):
    result = _existing_or_base(args.case, args.outdir)
    deck_data = _load(args.deck)
    build = _load(args.build_report, {})
    render = _load(args.render_report, {})
    quality = _load(args.quality_report, {})
    evidence = _load(args.evidence_report, {})
    exceptions = []
    for stage, report in (("build", build), ("render", render), ("quality", quality)):
        for problem in report.get("problems", []) or []:
            exceptions.append({"stage": stage, "detail": problem})
    if evidence:
        summary = evidence.get("summary", {})
        if summary.get("total", 0) == 0 or summary.get("found") != summary.get("total"):
            exceptions.append({"stage": "evidence", "detail": "引语未全部逐字命中或定位不匹配"})

    pptx_ok = os.path.isfile(args.pptx) and os.path.getsize(args.pptx) > 0
    if not pptx_ok:
        exceptions.append({"stage": "build", "detail": "PPTX 不存在或为空"})
    result["editable_source"] = ({"path": os.path.abspath(args.pptx), "format": "pptx",
                                  "bytes": os.path.getsize(args.pptx), "sha256": _sha256(args.pptx),
                                  "notes": "原生文本框/图片/表格可逐页编辑"}
                                 if pptx_ok else None)
    files = [os.path.abspath(x) for x in render.get("files", []) if os.path.isfile(x)]
    pdf = next((x for x in files if x.lower().endswith(".pdf")), None)
    pngs = [x for x in files if x.lower().endswith(".png")]
    result["export_artifact"] = {
        "path": pdf, "previews": pngs, "files": files,
        "engine": render.get("engine"), "dpi": render.get("dpi"),
        "renderer_version": render.get("renderer_version") or render.get("soffice_version"),
        "pptx_pages": render.get("pptx_pages"), "pdf_pages": render.get("pdf_pages"),
        "png_pages": render.get("png_pages"), "fonts": render.get("fonts", []),
        "office_verified": bool(render.get("office_verified")),
        "input_sha256": render.get("input_sha256"), "pdf_sha256": render.get("pdf_sha256"),
    }
    if not pdf or not pngs:
        exceptions.append({"stage": "render", "detail": "缺少真实 PDF 或逐页 PNG；不得仅交 SVG 诊断稿"})

    content_map, _ = deck_mod.evidence(deck_data)
    result["content_map"] = content_map
    checks = list(quality.get("checks", []) or [])
    checks.extend([
        {"check": "build_ok", "value": build.get("ok"), "pass": bool(build.get("ok"))},
        {"check": "editable_pptx_exists", "value": pptx_ok, "pass": pptx_ok},
        {"check": "office_render_verified", "value": bool(render.get("office_verified")),
         "pass": bool(render.get("office_verified"))},
        {"check": "render_page_alignment", "value": {"pptx": render.get("pptx_pages"),
                                                      "pdf": render.get("pdf_pages"),
                                                      "png": render.get("png_pages")},
         "pass": bool(render.get("pptx_pages") and render.get("pptx_pages") == render.get("pdf_pages") == render.get("png_pages"))},
    ])
    if evidence:
        checks.append({"check": "evidence_exactness", "value": evidence.get("summary"),
                       "pass": evidence.get("summary", {}).get("total", 0) > 0 and
                               evidence.get("summary", {}).get("found") == evidence.get("summary", {}).get("total")})
    result["compliance_checks"] = checks
    # 保留此前异常，去除完全相同的重复项。
    all_exceptions = result.get("exceptions", []) + exceptions
    seen = set()
    result["exceptions"] = [x for x in all_exceptions
                            if not (json.dumps(x, ensure_ascii=False, sort_keys=True) in seen or
                                    seen.add(json.dumps(x, ensure_ascii=False, sort_keys=True)))]
    result["uncertainties"] = [{"slide": s.get("id"), "detail": s["uncertainty"]}
                               for s in deck_mod.slides_of(deck_data) if s.get("uncertainty")]
    result["limitations"] = list(dict.fromkeys(result.get("limitations", []) +
                                                build.get("warnings", []) + render.get("warnings", []) +
                                                quality.get("warnings", [])))
    result["metadata"] = {"generated_at": _now(), "python": platform.python_version(),
                          "build_engine": build.get("engine"), "render_engine": render.get("engine"),
                           "renderer_version": render.get("renderer_version") or render.get("soffice_version"),
                           "deck_sha256": _sha256(args.deck) if os.path.isfile(args.deck) else None,
                           "pptx_sha256": _sha256(args.pptx) if pptx_ok else None,
                          "template_applied": bool(build.get("template_applied") or build.get("starting_deck_applied"))}
    required, enum, _ = contract.load_contract(args.case, None)
    success = not result["exceptions"] and pptx_ok and bool(render.get("office_verified"))
    result["status"] = _status_for(enum, "ok" if success else "partial")
    contract_problems, _ = contract.check_result(
        result, required, enum, base_dir=os.path.abspath(args.outdir),
        expected_case_id=contract.find_case_id(args.case))
    for problem in contract_problems:
        item = {"stage": "contract", "detail": problem}
        if item not in result["exceptions"]:
            result["exceptions"].append(item)
    if contract_problems:
        success = False
        result["status"] = _status_for(enum, "partial")
    _append_log(result, "finalize", "由 deck/构建/渲染/机检报告汇总；状态按实测确定")
    path = _write_atomic(result, args.outdir, args.workdir)
    print(json.dumps({"ok": success, "result": path,
                      "status": result["status"], "exceptions": len(result["exceptions"])},
                     ensure_ascii=False))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    common = ["--case", "--outdir", "--workdir"]
    for name, fn in (("init", do_init), ("fail", do_fail), ("finalize", do_finalize)):
        p = sub.add_parser(name)
        p.add_argument("--case", default="/input/case.json")
        p.add_argument("--outdir", default="/app/output")
        p.add_argument("--workdir", default="/app/work")
        p.set_defaults(fn=fn)
        if name == "fail":
            p.add_argument("--stage", required=True)
            p.add_argument("--message", required=True)
        if name == "finalize":
            p.add_argument("--deck", required=True)
            p.add_argument("--pptx", required=True)
            p.add_argument("--build-report", required=True)
            p.add_argument("--render-report", required=True)
            p.add_argument("--quality-report", default=None)
            p.add_argument("--evidence-report", default=None)
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
