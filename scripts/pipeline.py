#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Three-stage paper-to-academic-PPT orchestration.

prepare: inventory/extract/inspect and scaffold deck.json (never scientific authoring).
agent:   replace the obvious authoring placeholders using the extracted evidence.
finish:  audit, build, verify evidence, render, finalize, and check the contract.

Only the standard library is used here; the existing Skill modules provide their
optional PDF/PPTX/rendering backends.  No subprocess return code is hidden: this
module calls those backends directly and persists their actual reports.
"""
import argparse
import contextlib
import hashlib
import io
import json
import math
import os
import re
import sys
import tempfile
import zipfile

# Do not create or refresh __pycache__ files in a read-only/submitted Skill.
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import assets  # noqa: E402
import audit  # noqa: E402
import contract  # noqa: E402
import deck as deck_mod  # noqa: E402
import evidence  # noqa: E402
import pdf_text  # noqa: E402
import quality  # noqa: E402
import render  # noqa: E402
import run_case  # noqa: E402


CAPTION_RE = re.compile(
    r"(?im)^[\t \ufeff]*(?:Fig(?:ure)?\.?|Table|图|表)[\t ]*"
    r"(?:[A-Za-z]?\d+[A-Za-z]?(?:[.-]\d+[A-Za-z]?)*|[IVXLCDM]+|[一二三四五六七八九十百千万]+)"
    r"(?=$|[\s:：.\-–—|()（）])"
)
CUE_PATTERNS = {
    "figure/table": re.compile(r"(?im)^\s*(?:fig(?:ure)?\.?|table|图|表)\s*[A-Za-z]?\d+"),
    "results": re.compile(
        r"(?i)\b(?:results?|findings?|we (?:found|observe|show)|achiev\w*|outperform\w*|"
        r"accuracy|significant(?:ly)?|evaluation|experiments?)\b|结果|发现|表明|显著|实验|提升|优于"
    ),
    "methods": re.compile(
        r"(?i)\b(?:methods?|methodology|approach|we (?:propose|present|use|develop)|"
        r"algorithm|model|dataset|implementation)\b|方法|方法学|提出|采用|模型|算法|数据集"
    ),
    "problem/gap": re.compile(
        r"(?i)\b(?:problem|challenge|gap|however|remains?|lack(?:s|ing)?|limited|"
        r"open question|motivation)\b|问题|挑战|缺口|然而|尚未|缺乏|不足|受限|动机"
    ),
    "limitations": re.compile(
        r"(?i)\b(?:limitations?|threats? to validity|future work|restricted by|"
        r"does not|cannot|uncertain(?:ty)?)\b|局限|限制|未来工作|不确定|不能|无法"
    ),
    "orientation": re.compile(
        r"(?i)\b(?:abstract|introduction|conclusion|discussion|summary)\b|摘要|引言|结论|讨论|总结"
    ),
}
ROLE_KIND = {
    "title": "title", "results": "result", "overview": "content",
    "problem": "content", "method": "content", "discussion": "content",
    "limitations": "content", "conclusion": "content",
}
ROLE_WEIGHT = {
    "title": 0.65, "overview": 1.0, "problem": 1.0, "method": 1.15,
    "results": 1.35, "discussion": 1.0, "limitations": 0.85, "conclusion": 0.75,
}
TRANSIENT_STAGES = {"build", "render", "quality", "audit", "evidence", "contract", "finish"}


def load_json(path):
    with open(path, "r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def read_text(path):
    with open(path, "r", encoding="utf-8-sig") as handle:
        return handle.read()


def write_text(path, text):
    path = os.path.abspath(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".pipeline-", dir=os.path.dirname(path))
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)
    return path


def write_json(path, value):
    return write_text(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def absolute(path):
    return os.path.abspath(os.path.expanduser(str(path)))


def same_path(left, right):
    return os.path.normcase(absolute(left)) == os.path.normcase(absolute(right))


def existing_files(paths):
    result = []
    for path in paths:
        if path and os.path.isfile(path) and os.path.getsize(path) > 0:
            result.append(absolute(path))
    return sorted(set(result))


def emit(summary):
    print(json.dumps(summary, ensure_ascii=False, separators=(",", ":")))


def call_captured(function, *args, **kwargs):
    """Call a CLI-shaped backend without losing its real return value/report."""
    stream = io.StringIO()
    with contextlib.redirect_stdout(stream):
        value = function(*args, **kwargs)
    return value, stream.getvalue()


def initialize_result(case, outdir, workdir):
    args = argparse.Namespace(case=case, outdir=outdir, workdir=workdir)
    call_captured(run_case.do_init, args)
    path = os.path.join(outdir, "result.json")
    if not os.path.isfile(path):
        raise OSError("run_case.py init did not create %s" % path)
    return path


def status_value(case, canonical):
    _, enum, _ = contract.load_contract(case, None)
    return run_case._status_for(enum, canonical)


def clean_transient_exceptions(result):
    kept = []
    for item in result.get("exceptions", []) or []:
        stage = item.get("stage") if isinstance(item, dict) else None
        if stage not in TRANSIENT_STAGES:
            kept.append(item)
    result["exceptions"] = kept


def update_prepare_result(case, outdir, workdir, warnings, error=None):
    """Keep prepare warnings as limitations, not permanent finish failures."""
    result = run_case._existing_or_base(case, outdir)
    result.setdefault("limitations", [])
    result["limitations"] = list(dict.fromkeys(result["limitations"] + list(warnings)))
    metadata = result.get("metadata") if isinstance(result.get("metadata"), dict) else {}
    metadata["prepare_warnings"] = list(warnings)
    result["metadata"] = metadata
    if error:
        result["status"] = status_value(case, "input_error")
        item = {"stage": "prepare", "detail": error}
        if item not in result.setdefault("exceptions", []):
            result["exceptions"].append(item)
        run_case._append_log(result, "prepare", error)
    else:
        run_case._append_log(result, "prepare", "inventory/extraction/scaffold complete; deck requires authoring")
    return run_case._write_atomic(result, outdir, workdir)


def inventory(input_dir):
    entries, warnings = [], []
    for root, directories, files in os.walk(input_dir, followlinks=False):
        directories.sort()
        for name in sorted(files):
            path = os.path.join(root, name)
            if not os.path.isfile(path):
                continue
            extension = os.path.splitext(name)[1].lower()
            kind = {
                ".pdf": "pdf", ".pptx": "pptx", ".potx": "pptx", ".ppt": "ppt",
                ".json": "json", ".txt": "text", ".md": "markdown",
                ".png": "image", ".jpg": "image", ".jpeg": "image",
                ".csv": "table", ".tsv": "table", ".docx": "document",
            }.get(extension, extension.lstrip(".") or "file")
            item = {"path": absolute(path), "size": os.path.getsize(path), "sha256": None, "type": kind}
            try:
                item["sha256"] = sha256(path)
            except OSError as exc:
                item["error"] = str(exc)
                warnings.append("inventory: cannot hash %s: %s" % (path, exc))
            entries.append(item)
    entries.sort(key=lambda item: os.path.normcase(item["path"]))
    return entries, warnings


def norm_key(value):
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", str(value).lower())


def walk_values(value, trail=(), depth=0):
    if depth > 16:
        return
    if isinstance(value, dict):
        for key, child in value.items():
            current = trail + (str(key),)
            yield current, child
            yield from walk_values(child, current, depth + 1)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from walk_values(child, trail + (str(index),), depth + 1)


def task_text(case, raw):
    keys = {
        "task", "tasktext", "prompt", "userprompt", "request", "instruction", "instructions",
        "description", "objective", "requirement", "requirements", "任务", "要求", "说明",
    }
    found = []
    for trail, value in walk_values(case):
        if trail and norm_key(trail[-1]) in keys:
            if isinstance(value, str):
                found.append(value)
            elif isinstance(value, (dict, list)):
                found.append(json.dumps(value, ensure_ascii=False))
    return "\n".join(dict.fromkeys(x for x in found if x.strip())) or raw


def positive_int(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, float):
        return int(value) if value > 0 and value.is_integer() else None
    if isinstance(value, str):
        match = re.fullmatch(r"\s*(\d+)\s*(?:slides?|pages?|页)?\s*", value, re.I)
        if match and int(match.group(1)) > 0:
            return int(match.group(1))
    return None


def positive_number(value, generic_duration=False):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number if math.isfinite(number) and number > 0 else None
    if not isinstance(value, str):
        return None
    match = re.search(r"(\d+(?:\.\d+)?)\s*(hours?|hrs?|小时|minutes?|mins?|分钟)?", value, re.I)
    if not match:
        return None
    number = float(match.group(1))
    unit = (match.group(2) or "").lower()
    if unit.startswith(("hour", "hr")) or unit == "小时":
        number *= 60
    elif not unit and not generic_duration:
        return None
    return number if math.isfinite(number) and number > 0 else None


def language_value(value):
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    compact = text.lower().replace("_", "-")
    if compact in {"zh", "zh-cn", "zh-hans", "chinese", "中文", "汉语", "汉语"} or "中文" in text:
        return "zh"
    if compact in {"en", "en-us", "en-gb", "english", "英文", "英语"}:
        return "en"
    return text


def constraint_observations(case, text):
    aliases = {
        "slide_count": {
            "slidecount", "exactslidecount", "slidecountexact", "slides", "nslides", "numslides",
            "numberofslides", "totalslides", "slidetotal", "requiredslides", "requiredslidecount",
            "pagecount", "exactpagecount", "exactpages", "totalpages", "pagetotal", "requiredpages",
            "slidesnumber", "页数", "幻灯片数",
        },
        "max_pages": {
            "maxpages", "maxpage", "maximumpages", "maximumpage", "maxslidecount", "maximumslides",
            "maxnumslides", "pagesmax", "slidesmax", "pagelimit", "pagecap", "slidelimit",
            "maxslides", "uptopages", "upperpagecount", "最大页数", "页数上限", "最多页数",
        },
        "duration_min": {
            "durationmin", "durationmins", "durationminute", "durationminutes", "durationinminutes",
            "presentationminutes", "presentationdurationmin", "talkminutes", "talkdurationmin",
            "minutes", "时长分钟", "汇报时长", "演讲时长",
        },
        "audience": {"audience", "targetaudience", "presentationaudience", "audiencetype", "listeners",
                     "targetlisteners", "听众", "受众", "汇报对象"},
        "language": {"language", "lang", "presentationlanguage", "outputlanguage", "outputlang",
                     "decklanguage", "语言", "汇报语言"},
    }
    observations = {name: [] for name in aliases}
    generic_duration = {"duration", "talkduration", "presentationduration", "时长"}
    for trail, value in walk_values(case):
        if not trail:
            continue
        key = norm_key(trail[-1])
        for name, names in aliases.items():
            if key not in names:
                continue
            if name in {"slide_count", "max_pages"}:
                parsed = positive_int(value)
            elif name == "duration_min":
                parsed = positive_number(value)
            elif name == "language":
                parsed = language_value(value)
            else:
                parsed = value.strip() if isinstance(value, str) and value.strip() else None
            if parsed is not None:
                observations[name].append({"value": parsed, "source": ".".join(trail)})
        if key in generic_duration:
            parsed = positive_number(value, generic_duration=True)
            if parsed is not None:
                observations["duration_min"].append({"value": parsed, "source": ".".join(trail)})

    # Text limits are masked before exact-count extraction: "up to 10 pages"
    # must never become an exact ten-slide requirement.  A range such as
    # "10-12 pages" is an upper bound, and a time range keeps its lower bound.
    masked = text
    range_patterns = [
        r"(?i)\b(\d+)\s*(?:-|–|—|~|to)\s*(\d+)\s*(?:slides?|pages?)\b",
        r"(?<![0-9])(\d+)\s*(?:-|–|—|~|至)\s*(\d+)\s*页",
    ]
    for pattern in range_patterns:
        for match in list(re.finditer(pattern, masked)):
            observations["max_pages"].append({"value": int(match.group(2)), "source": "task_text",
                                              "note": "range upper bound; lower=%s" % match.group(1)})
        masked = re.sub(pattern, lambda m: " " * len(m.group(0)), masked)
    max_patterns = [
        r"(?i)\b(?:at most|no more than|up to|maximum(?: of)?|max(?:imum)?)\s*:?[ \t]*(\d+)\s*(?:slides?|pages?)?",
        r"(?i)\b(\d+)\s*(?:slides?|pages?)\s*(?:maximum|max|or fewer)",
        r"(?:最多|不超过|至多|上限为?|页数上限)\s*(\d+)\s*页",
    ]
    for pattern in max_patterns:
        for match in list(re.finditer(pattern, masked)):
            observations["max_pages"].append({"value": int(match.group(1)), "source": "task_text"})
        masked = re.sub(pattern, lambda m: " " * len(m.group(0)), masked)
    exact_patterns = [
        r"(?i)\b(?:exactly|a total of|total of)\s+(\d+)\s+(?:slides?|pages?)",
        r"(?i)\b(\d+)[- ](?:slide|page)\s+(?:deck|presentation|talk)",
        r"(?:共|固定为?|恰好|正好)\s*(\d+)\s*页",
        r"(?i)(?<![A-Za-z0-9_])(\d+)\s+(?:slides?|pages?)(?![A-Za-z0-9_])",
        r"(?<![0-9])(\d+)\s*页",
    ]
    for pattern in exact_patterns:
        for match in re.finditer(pattern, masked):
            observations["slide_count"].append({"value": int(match.group(1)), "source": "task_text"})
    duration_text = re.sub(
        r"(?i)(\d+(?:\.\d+)?)\s*(?:-|–|—|~|to|至)\s*(\d+(?:\.\d+)?)\s*(minutes?|mins?|分钟)",
        lambda m: m.group(1) + " " + m.group(3), text)
    for pattern in [r"(?i)\b(\d+(?:\.\d+)?)\s*(?:minutes?|mins?)\b", r"(\d+(?:\.\d+)?)\s*分钟"]:
        for match in re.finditer(pattern, duration_text):
            observations["duration_min"].append({"value": float(match.group(1)), "source": "task_text"})
    audience_match = re.search(r"(?im)\b(?:target )?audience\s*[:=]\s*([^\n.;]+)|听众\s*[:：]\s*([^\n。；]+)", text)
    if audience_match:
        value = next((x for x in audience_match.groups() if x), "").strip()
        if value:
            observations["audience"].append({"value": value, "source": "task_text"})
    language_match = re.search(r"(?i)\blanguage\s*[:=]\s*(english|chinese|en|zh(?:-cn)?)|语言\s*[:：]\s*(中文|英文|英语|汉语)", text)
    if language_match:
        value = next((x for x in language_match.groups() if x), None)
        parsed = language_value(value)
        if parsed:
            observations["language"].append({"value": parsed, "source": "task_text"})
    return observations


def unique_observation(items):
    values = []
    for item in items:
        if not any(item["value"] == old["value"] for old in values):
            values.append(item)
    return (values[0]["value"] if len(values) == 1 else None), values


def extract_constraints(case, text, start_count=None):
    observations = constraint_observations(case, text)
    constraints, unresolved = {}, []
    for name, items in observations.items():
        value, distinct = unique_observation(items)
        constraints[name] = value
        constraints[name + "_observations"] = items
        if len(distinct) > 1:
            unresolved.append({
                "kind": "constraint_conflict", "constraint": name,
                "detail": "conflicting %s values: %s" % (name, [x["value"] for x in distinct]),
                "blocking_at_finish": False,
            })
    exact = constraints.get("slide_count")
    maximum = constraints.get("max_pages")
    duration = constraints.get("duration_min")
    if exact and maximum and exact > maximum:
        unresolved.append({
            "kind": "constraint_conflict", "constraint": "slide_count/max_pages",
            "detail": "exact slide_count=%d exceeds max_pages=%d; exact count takes precedence" % (exact, maximum),
            "blocking_at_finish": False,
        })
    planned = exact
    basis = "exact slide_count" if exact else None
    if planned is None and duration:
        planned = max(1, int(round(duration)))
        basis = "planned: one slide per duration minute"
        if maximum:
            planned = min(planned, maximum)
            basis += ", capped by max_pages"
    if planned is None and maximum:
        planned = maximum
        basis = "planned: initial scaffold uses the page allowance; max_pages remains an upper bound"
    if planned is None and start_count:
        planned = start_count
        basis = "planned: existing starting-deck page count"
    if planned is None:
        unresolved.append({
            "kind": "slide_count_unresolved",
            "detail": "no exact or defensibly planned slide count; set meta.slide_count or meta.max_pages while authoring",
            "blocking_at_finish": True,
        })
    constraints.update({
        "scaffold_slide_count": planned, "slide_count_kind": "exact" if exact else ("planned" if planned else None),
        "planning_basis": basis, "slide_count_precedence": "slide_count overrides max_pages",
    })
    return constraints, unresolved


def resolve_file(value, roots):
    if not isinstance(value, str) or not value.strip():
        return None
    value = os.path.expanduser(value.strip().strip('"'))
    candidates = [value] if os.path.isabs(value) else [os.path.join(root, value) for root in roots]
    for candidate in candidates:
        path = absolute(candidate)
        if os.path.isfile(path) and os.path.getsize(path) > 0:
            return path
    return None


def path_role(trail, extension):
    keys = [norm_key(x) for x in trail if not str(x).isdigit()]
    joined = ".".join(keys)
    last = keys[-1] if keys else ""
    if extension == ".pdf":
        if last in {"paper", "pdf", "paperpath", "pdfpath", "primarypdf", "sourcepdf", "manuscript", "article"}:
            return "paper", 120
        if any(x in joined for x in ("paper", "pdf", "manuscript", "article")):
            return "paper", 90
        return None, 0
    if extension not in {".pptx", ".potx"}:
        return None, 0
    start_names = {"startdeck", "startingdeck", "startdeckpath", "existingdeck", "originaldeck", "basedeck", "draftdeck", "inputdeck"}
    template_names = {"template", "templatepath", "pptxtemplate", "decktemplate", "presentationtemplate", "themefile"}
    if last in start_names:
        return "start_deck", 120
    if last in template_names:
        return "template", 120
    if any(x in joined for x in ("startdeck", "startingdeck", "existingdeck", "originaldeck", "basedeck")):
        return "start_deck", 90
    if any(x in joined for x in ("template", "theme", "master", "layout")):
        return "template", 90
    return "pptx_unclassified", 10


def case_path_candidates(case, case_dir, input_dir):
    candidates = []
    roots = [case_dir, input_dir, os.getcwd()]
    for trail, value in walk_values(case):
        if not isinstance(value, str):
            continue
        stripped = value.strip().strip('"')
        extension = os.path.splitext(stripped)[1].lower()
        if extension not in {".pdf", ".pptx", ".potx"}:
            continue
        role, score = path_role(trail, extension)
        if not role:
            continue
        resolved = resolve_file(stripped, roots)
        candidates.append({
            "role": role, "score": score, "raw": stripped, "path": resolved,
            "source": ".".join(trail), "missing": resolved is None,
        })
    return candidates


def choose_case_candidate(candidates, role):
    relevant = [x for x in candidates if x["role"] == role]
    if not relevant:
        return None, None
    highest = max(x["score"] for x in relevant)
    relevant = [x for x in relevant if x["score"] == highest]
    paths = {os.path.normcase(x["path"]) for x in relevant if x["path"]}
    if len(paths) == 1 and not any(x["missing"] for x in relevant):
        return next(x["path"] for x in relevant if x["path"]), None
    if len(paths) == 1 and all(x["path"] for x in relevant):
        return relevant[0]["path"], None
    return None, {
        "kind": role + "_unresolved",
        "detail": "case path hints do not resolve to one existing %s: %s" %
                  (role, [{"path": x["raw"], "source": x["source"], "missing": x["missing"]} for x in relevant]),
        "candidates": [x["path"] or x["raw"] for x in relevant],
        "blocking_at_finish": role == "paper",
    }


def filename_role(path):
    name = os.path.basename(path).lower()
    start = bool(re.search(r"(?:^|[-_. ])(?:start|starting|existing|original|draft|old)(?:[-_. ]|$)", name))
    template = "template" in name or "theme" in name or "master" in name
    return "start_deck" if start and not template else ("template" if template and not start else None)


def resolve_inputs(args, case, inventory_entries, raw_case, unresolved):
    input_dir = absolute(args.input_dir)
    case_dir = os.path.dirname(absolute(args.case))
    candidates = case_path_candidates(case, case_dir, input_dir)
    roots = [os.getcwd(), case_dir, input_dir]
    errors = []
    resolved = {"paper": None, "template": None, "start_deck": None}

    if args.paper:
        resolved["paper"] = resolve_file(args.paper, roots)
        if not resolved["paper"]:
            errors.append("--paper is missing or empty: %s" % args.paper)
    else:
        chosen, issue = choose_case_candidate(candidates, "paper")
        resolved["paper"] = chosen
        if issue:
            errors.append(issue["detail"])
            unresolved.append(issue)
        if not chosen and not issue:
            pdfs = [x["path"] for x in inventory_entries if x["type"] == "pdf"]
            if len(pdfs) == 1:
                resolved["paper"] = pdfs[0]
            elif not pdfs:
                errors.append("no primary PDF found; pass --paper PATH or add paper_path to case.json")
            else:
                detail = "multiple inventory PDFs; pass --paper to choose: %s" % pdfs
                errors.append(detail)
                unresolved.append({"kind": "paper_unresolved", "detail": detail,
                                   "candidates": pdfs, "blocking_at_finish": True})

    explicit_base = bool(args.template or args.start_deck)
    if args.template and args.start_deck:
        errors.append("--template and --start-deck are alternative base modes; pass only one")
    if args.template:
        resolved["template"] = resolve_file(args.template, roots)
        if not resolved["template"]:
            errors.append("--template is missing or empty: %s" % args.template)
    if args.start_deck:
        resolved["start_deck"] = resolve_file(args.start_deck, roots)
        if not resolved["start_deck"]:
            errors.append("--start-deck is missing or empty: %s" % args.start_deck)

    if not explicit_base:
        template, template_issue = choose_case_candidate(candidates, "template")
        start, start_issue = choose_case_candidate(candidates, "start_deck")
        for issue in (template_issue, start_issue):
            if issue:
                issue["blocking_at_finish"] = True
                unresolved.append(issue)
        if template and start:
            unresolved.append({
                "kind": "base_mode_unresolved",
                "detail": "case names both a template and a starting deck; choose one in deck.meta before finish",
                "candidates": [template, start], "blocking_at_finish": True,
            })
        else:
            resolved["template"], resolved["start_deck"] = template, start
        if not template and not start and not template_issue and not start_issue:
            pptxs = [x["path"] for x in inventory_entries if x["type"] == "pptx"]
            roles = {path: filename_role(path) for path in pptxs}
            hinted = {role for role in roles.values() if role}
            if len(pptxs) == 1 and roles[pptxs[0]]:
                resolved[roles[pptxs[0]]] = pptxs[0]
            else:
                lowered = raw_case.lower()
                global_roles = set()
                if re.search(r"\b(?:start(?:ing)?|existing|original) (?:deck|pptx)|起始\s*(?:deck|pptx)?", lowered):
                    global_roles.add("start_deck")
                if re.search(r"\btemplate\b|模板", lowered):
                    global_roles.add("template")
                if len(pptxs) == 1 and len(global_roles) == 1:
                    resolved[next(iter(global_roles))] = pptxs[0]
                elif len(hinted) == 1 and len(pptxs) == sum(1 for x in roles.values() if x):
                    role = next(iter(hinted))
                    matches = [path for path in pptxs if roles[path] == role]
                    if len(matches) == 1:
                        resolved[role] = matches[0]
                if pptxs and not resolved["template"] and not resolved["start_deck"]:
                    unresolved.append({
                        "kind": "pptx_role_ambiguous",
                        "detail": "PPTX template vs starting-deck role is unresolved; pass --template/--start-deck or set exactly one deck.meta field",
                        "candidates": pptxs, "blocking_at_finish": True,
                    })
    for key in ("template", "start_deck"):
        path = resolved[key]
        allowed = {".pptx", ".potx"} if key == "template" else {".pptx"}
        if path and os.path.splitext(path)[1].lower() not in allowed:
            errors.append("%s must be a .pptx%s file: %s" %
                          (key.replace("_", "-"), "/.potx" if key == "template" else "", path))
    return resolved, errors


def extract_pdf(paper, blocks_path, text_path):
    engine, blocks, pages = pdf_text.extract(paper, None)
    write_json(blocks_path, {"engine": engine, "pages": len(pages), "blocks": blocks})
    with open(text_path, "w", encoding="utf-8", newline="\n") as handle:
        for page in pages:
            handle.write("\f\n===== PAGE %s =====\n" % page["page"])
            handle.write(page["text"])
            handle.write("\n")
    return engine, blocks, len(pages)


def evidence_candidates(paper, blocks, output, maximum=40):
    ranked = []
    for index, block in enumerate(blocks):
        if not isinstance(block, dict) or not isinstance(block.get("text"), str) or not block["text"].strip():
            continue
        text = block["text"]
        cues = [name for name, pattern in CUE_PATTERNS.items() if pattern.search(text)]
        score = 0
        for cue in cues:
            score += {"figure/table": 10, "results": 6, "methods": 5,
                      "problem/gap": 5, "limitations": 5, "orientation": 2}[cue]
        if CAPTION_RE.search(text):
            score += 5
        if block.get("page") == 1:
            score += 0.25
        if cues:
            candidate = dict(block)  # full text/bbox/locator are deliberately retained
            candidate.update({"score": score, "cues": cues, "source_index": index})
            ranked.append(candidate)
    ranked.sort(key=lambda item: (-item["score"], item.get("page") or 0,
                                  item.get("block") if item.get("block") is not None else 10**9,
                                  item.get("locator") or ""))
    selected = ranked[:maximum]
    for rank, item in enumerate(selected, 1):
        item["rank"] = rank
    report = {
        "paper": absolute(paper), "total_blocks": len(blocks), "eligible_blocks": len(ranked),
        "max_candidates": maximum, "selection": "deterministic cue ranking; extraction only, not authored claims",
        "candidates": selected,
    }
    write_json(output, report)
    return report


def inspect_base(base, output):
    try:
        report = deck_mod.inspect(base)
    except Exception as exc:  # optional python-pptx/backend failure
        report = {"path": base, "problems": ["inspect failed: %s" % exc]}
    write_json(output, report)
    return report


def normalize_template(path, workdir):
    """Convert a .potx package to a working .pptx without altering its masters."""
    if os.path.splitext(path)[1].lower() != ".potx":
        return path
    destination = os.path.join(workdir, "normalized-template.pptx")
    temporary = destination + ".tmp"
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as target:
        for info in source.infolist():
            data = source.read(info.filename)
            if info.filename == "[Content_Types].xml":
                data = data.replace(
                    b"application/vnd.openxmlformats-officedocument.presentationml.template.main+xml",
                    b"application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml",
                )
            target.writestr(info, data)
    os.replace(temporary, destination)
    return destination


def pptx_page_count(path):
    try:
        with zipfile.ZipFile(path) as package:
            return len([name for name in package.namelist()
                        if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)])
    except (OSError, zipfile.BadZipFile):
        return None


def roles_for(count):
    if count <= 0:
        return []
    if count == 1:
        return ["overview"]
    if count == 2:
        return ["title", "overview"]
    if count == 3:
        return ["title", "overview", "conclusion"]
    if count == 4:
        return ["title", "problem", "results", "conclusion"]
    if count == 5:
        return ["title", "problem", "method", "results", "conclusion"]
    if count <= 8:
        return (["title", "problem", "method"] + ["results"] * (count - 5)
                + ["limitations", "conclusion"])
    # Fixed section ordering, with extra pages allocated deterministically.
    body_count = count - 3  # title, limitations, conclusion are outside the body
    counts = {"problem": 1, "method": 1, "results": 1, "discussion": 1}
    cycle = ["results", "method", "results", "discussion", "problem"]
    for index in range(body_count - 4):
        counts[cycle[index % len(cycle)]] += 1
    return (["title"] + ["problem"] * counts["problem"] + ["method"] * counts["method"]
            + ["results"] * counts["results"] + ["discussion"] * counts["discussion"]
            + ["limitations", "conclusion"])


def allocate_seconds(roles, duration_min):
    if not roles or not duration_min:
        return []
    total = int(round(float(duration_min) * 60))
    weights = [ROLE_WEIGHT.get(role, 1.0) for role in roles]
    denominator = sum(weights)
    raw = [total * weight / denominator for weight in weights]
    seconds = [int(math.floor(value)) for value in raw]
    remainder = total - sum(seconds)
    order = sorted(range(len(roles)), key=lambda i: (-(raw[i] - seconds[i]), i))
    for index in order[:remainder]:
        seconds[index] += 1
    return seconds


def scaffold_deck(constraints, paper, template, start_deck, start_count=0, start_titles=None):
    count = constraints.get("scaffold_slide_count") or 0
    roles = roles_for(count)
    meta = {"ratio": "16:9", "source_paper": paper}
    for name in ("audience", "language", "duration_min"):
        if constraints.get(name) is not None:
            meta[name] = constraints[name]
    if constraints.get("slide_count"):
        meta["slide_count"] = constraints["slide_count"]
    elif constraints.get("max_pages"):
        meta["max_pages"] = constraints["max_pages"]
    if constraints.get("slide_count_kind") == "planned":
        meta["planned_slide_count"] = count
        meta["planning_basis"] = constraints.get("planning_basis")
    if template:
        meta["template"] = template
    if start_deck:
        meta["starting_deck"] = start_deck
    slides = []
    seconds = allocate_seconds(roles, constraints.get("duration_min"))
    start_titles = start_titles or []
    for index, role in enumerate(roles):
        slide = {
            "id": "s%02d" % (index + 1), "role": role, "kind": ROLE_KIND.get(role, "content"),
            "title": "[待撰写:%s]" % role, "bullets": ["[待撰写:%s supporting point]" % role],
            "notes": "", "source": {},
        }
        if seconds:
            slide["seconds"] = seconds[index]
        if start_deck:
            slide["target"] = min(index + 1, max(1, start_count))
            if index < start_count:
                slide["op"] = "replace"
            else:
                slide["op"] = "insert"
                slide["after"] = start_count
        slides.append(slide)
    if start_deck and count < start_count:
        for target in range(count + 1, start_count + 1):
            title = start_titles[target - 1] if target <= len(start_titles) else "Delete original page %d" % target
            slides.append({"id": "delete-%02d" % target, "role": "delete", "kind": "content",
                           "title": title, "op": "delete", "target": target, "notes": "", "source": {}})
    return {"meta": meta, "slides": slides}


def authoring_text(case_id, deck_path, constraints, unresolved, preserved, start_deck):
    exact = constraints.get("slide_count")
    planned = constraints.get("scaffold_slide_count")
    count_line = ("exact slide_count=%s; do not change the final count" % exact if exact else
                  ("planned scaffold=%s (%s); max_pages is only an upper bound" %
                   (planned, constraints.get("planning_basis")) if planned else
                   "slide count unresolved; set an evidence-independent case constraint before finish"))
    lines = [
        "# Authoring next steps", "", "Case: `%s`" % case_id,
        "Deck: `%s`" % deck_path, "", "- " + count_line,
        "- duration_min=%s; audience=%s; language=%s" %
        (constraints.get("duration_min"), constraints.get("audience"), constraints.get("language")),
        "- Run `pipeline.py draft --workdir <workdir>` first: it fills every slide with verbatim source text, verified quotes and role-appropriate notes, and attaches precise figure crops where available.",
        "- Then rewrite the draft as the author: concise claim titles, the minimum supporting bullets, richer notes, and `uncertainty` where evidence is weak. Remove `meta.draft` once reviewed.",
        "- Read `evidence_candidates.json` first, then consult `blocks.json`/`paper.txt` for full context.",
        "- Replace every `[待撰写:...]`; write one grounded claim per slide and no invented facts or numbers.",
        "- Every non-title content slide needs nonempty `notes` and `source.locator`; add an exact `source.quote` and page whenever quoted.",
        "- Every displayed number must occur in linked text evidence or `source.transcription`; a computed result requires `derivation.expression` with evidenced constants.",
        "- Copy useful asset objects into `image`/`images`; inspect each crop and caption, then set `needs_review=false` only after actual review.",
        "- Keep the prescribed roles/seconds unless the case requires a deliberate, documented adjustment.",
    ]
    if preserved:
        lines.append("- The existing deck was preserved byte-for-byte because `--force` was not used; edit that authored deck.")
    if start_deck:
        lines.append("- Starting-deck mode: retain explicit `op`/`target`; inserts must not exceed the requested final count.")
    lines.append("- Harvested assets are candidates only; inspect `needs_review`, captions, units, and crop boxes before use.")
    if unresolved:
        lines.extend(["", "## Unresolved choices/constraints", ""])
        for issue in unresolved:
            lines.append("- %s: %s" % (issue.get("kind"), issue.get("detail")))
        lines.append("- Resolve applicable choices explicitly in `deck.meta` (and input arguments on the next prepare); do not guess.")
    lines.extend([
        "", "## Verify", "",
        "Run `pipeline.py finish --case <case.json> --workdir <workdir> --outdir <outdir>` after authoring.",
        "Add `--diagnostic` only for a labeled spec preview when Office fails; that preview is never Office verification.",
        "If finish writes `repair_plan.json`, apply its slide-specific actions and rerun finish.", "",
    ])
    return "\n".join(lines)


def cmd_prepare(args):
    args.input_dir = absolute(args.input_dir)
    args.workdir = absolute(args.workdir)
    args.outdir = absolute(args.outdir)
    args.case = absolute(args.case)
    os.makedirs(args.workdir, exist_ok=True)
    os.makedirs(args.outdir, exist_ok=True)
    generated = []
    try:
        raw_case = read_text(args.case)
        case = json.loads(raw_case)
        if not isinstance(case, dict):
            raise ValueError("case.json top level must be an object")
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        try:
            result = initialize_result(args.case, args.outdir, args.workdir)
            update_prepare_result(args.case, args.outdir, args.workdir, [], "cannot read case.json: %s" % exc)
            generated.append(result)
        except Exception:
            pass
        emit({"ok": False, "status": "input_error", "next_action": "fix --case JSON/path",
              "error": "cannot read case.json: %s" % exc, "generated_files": generated})
        return 1
    if not os.path.isdir(args.input_dir):
        result = initialize_result(args.case, args.outdir, args.workdir)
        message = "--input-dir is not a directory: %s" % args.input_dir
        update_prepare_result(args.case, args.outdir, args.workdir, [], message)
        emit({"ok": False, "status": "input_error", "next_action": "fix --input-dir",
              "error": message, "generated_files": [result]})
        return 1

    result_path = initialize_result(args.case, args.outdir, args.workdir)
    generated.append(result_path)
    case_id = contract.find_case_id(args.case)
    if case_id is None or not str(case_id).strip():
        message = "case_id is missing; copy it verbatim into case.json rather than inventing one"
        update_prepare_result(args.case, args.outdir, args.workdir, [], message)
        emit({"ok": False, "status": "input_error", "next_action": "add the real case_id",
              "error": message, "generated_files": generated})
        return 1
    required, status_enum, contract_notes = contract.load_contract(args.case, None)
    entries, warnings = inventory(args.input_dir)
    inventory_path = os.path.join(args.workdir, "input_inventory.json")
    write_json(inventory_path, {"input_dir": args.input_dir, "files": entries, "warnings": warnings})
    generated.append(inventory_path)

    unresolved = []
    resolved, errors = resolve_inputs(args, case, entries, raw_case, unresolved)
    if errors:
        message = "; ".join(errors)
        update_prepare_result(args.case, args.outdir, args.workdir, warnings, message)
        emit({"ok": False, "status": "input_error", "next_action": "resolve input paths/choices and rerun prepare",
              "error": message, "unresolved": unresolved, "generated_files": generated})
        return 1

    if resolved["template"]:
        try:
            resolved["template"] = normalize_template(resolved["template"], args.workdir)
        except Exception as exc:
            message = "template normalization failed: %s" % exc
            update_prepare_result(args.case, args.outdir, args.workdir, warnings, message)
            emit({"ok": False, "status": "input_error", "next_action": "provide a valid PPTX/POTX template",
                  "error": message, "generated_files": generated})
            return 1
    start_count = pptx_page_count(resolved["start_deck"]) if resolved["start_deck"] else 0
    if resolved["start_deck"] and start_count is None:
        message = "starting deck is not a readable PPTX package: %s" % resolved["start_deck"]
        update_prepare_result(args.case, args.outdir, args.workdir, warnings, message)
        emit({"ok": False, "status": "input_error", "next_action": "provide a valid starting .pptx",
              "error": message, "generated_files": generated})
        return 1
    actual_task = task_text(case, raw_case)
    constraints, constraint_issues = extract_constraints(case, actual_task, start_count or None)
    unresolved.extend(constraint_issues)
    warnings.extend(issue["detail"] for issue in unresolved)

    paths = {
        "case": args.case, "deck": os.path.join(args.workdir, "deck.json"),
        "blocks": os.path.join(args.workdir, "blocks.json"),
        "paper_text": os.path.join(args.workdir, "paper.txt"),
        "evidence_candidates": os.path.join(args.workdir, "evidence_candidates.json"),
        "template_inspect": os.path.join(args.workdir, "template_inspect.json"),
        "assets_manifest": os.path.join(args.workdir, "assets", "assets.json"),
        "inventory": inventory_path,
    }
    try:
        engine, blocks, page_count = extract_pdf(resolved["paper"], paths["blocks"], paths["paper_text"])
    except Exception as exc:
        message = "PDF extraction failed for %s: %s; install/use an available pdf_text.py backend or fix the PDF" % (resolved["paper"], exc)
        update_prepare_result(args.case, args.outdir, args.workdir, warnings, message)
        emit({"ok": False, "status": "input_error", "next_action": "fix the PDF or PDF extraction backend",
              "error": message, "generated_files": generated})
        return 1
    generated.extend([paths["blocks"], paths["paper_text"]])
    if not blocks:
        warnings.append("PDF extraction returned no text blocks (possible no_text_layer); do not invent paper content")
    candidates_report = evidence_candidates(resolved["paper"], blocks, paths["evidence_candidates"])
    generated.append(paths["evidence_candidates"])

    base = resolved["start_deck"] or resolved["template"]
    inspect_report = None
    if base:
        inspect_report = inspect_base(base, paths["template_inspect"])
        generated.append(paths["template_inspect"])
        for problem in inspect_report.get("problems", []) or []:
            warnings.append("deck inspect: %s" % problem)

    assets_status = "skipped_no_caption"
    if any(CAPTION_RE.search(str(block.get("text", ""))) for block in blocks if isinstance(block, dict)):
        try:
            code, output = call_captured(
                assets.harvest, resolved["paper"], paths["blocks"],
                os.path.join(args.workdir, "assets"), paths["assets_manifest"], max_pages=10, dpi=150,
            )
            assets_status = "ok" if code == 0 else "partial"
            if os.path.isfile(paths["assets_manifest"]):
                generated.append(paths["assets_manifest"])
            if code != 0:
                detail = output.strip() or "assets.harvest returned %s" % code
                warnings.append("asset harvest partial: %s" % detail[:1200])
        except Exception as exc:
            assets_status = "partial"
            warnings.append("asset harvest failed: %s" % exc)

    deck_exists = os.path.isfile(paths["deck"])
    preserved = deck_exists and not args.force
    if preserved:
        deck_status = "preserved"
        deck_hash = sha256(paths["deck"])
    else:
        start_titles = [x.get("title", "") for x in (inspect_report or {}).get("slides", [])]
        scaffold = scaffold_deck(constraints, resolved["paper"], resolved["template"], resolved["start_deck"],
                                 start_count or 0, start_titles)
        write_json(paths["deck"], scaffold)
        deck_status = "scaffolded"
        deck_hash = sha256(paths["deck"])
    generated.append(paths["deck"])

    manifest = {
        "schema_version": 1, "status": "awaiting_authoring", "case_id": str(case_id),
        "case_path": args.case, "input_dir": args.input_dir, "workdir": args.workdir, "outdir": args.outdir,
        "case_text": raw_case, "task_text": actual_task,
        "output_contract": {"required": required, "status_enum": status_enum, "notes": contract_notes},
        "inventory": entries, "paths": paths, "paper": resolved["paper"],
        "template": resolved["template"], "start_deck": resolved["start_deck"],
        "slide_count": constraints.get("slide_count"), "max_pages": constraints.get("max_pages"),
        "duration_min": constraints.get("duration_min"), "audience": constraints.get("audience"),
        "language": constraints.get("language"), "constraints": constraints,
        "unresolved": unresolved, "warnings": list(dict.fromkeys(warnings)),
        "pdf_extraction": {"engine": engine, "pages": page_count, "blocks": len(blocks)},
        "evidence_candidates": len(candidates_report["candidates"]),
        "assets_status": assets_status, "start_deck_original_pages": start_count,
        "deck": {"path": paths["deck"], "status": deck_status, "sha256": deck_hash,
                 "preserved": preserved, "force": bool(args.force)},
        "next_action": "agent runs pipeline.py draft, reviews/rewrites deck.json, then runs finish",
    }
    manifest_path = os.path.join(args.workdir, "manifest.json")
    paths["manifest"] = manifest_path
    authoring_path = os.path.join(args.workdir, "AUTHORING.md")
    write_text(authoring_path, authoring_text(str(case_id), paths["deck"], constraints, unresolved, preserved,
                                              bool(resolved["start_deck"])))
    generated.extend([authoring_path, manifest_path])
    manifest["generated_files"] = existing_files(generated)
    write_json(manifest_path, manifest)
    update_prepare_result(args.case, args.outdir, args.workdir, manifest["warnings"])
    emit({"ok": True, "status": "awaiting_authoring", "next_action": "run_pipeline_draft_then_review",
          "case_id": str(case_id), "deck_status": deck_status,
          "slide_count": constraints.get("scaffold_slide_count"),
          "slide_count_kind": constraints.get("slide_count_kind"),
          "warnings": len(manifest["warnings"]), "unresolved": len(unresolved),
          "manifest": manifest_path, "generated_files": manifest["generated_files"]})
    return 0


SENTENCE_SPLIT = re.compile(r"(?<=[.!?。！？;；])\s+")
ROLE_CUES = {
    "overview": ("orientation", "problem/gap"), "problem": ("problem/gap",),
    "method": ("methods",), "results": ("results",),
    "discussion": ("results", "limitations"), "limitations": ("limitations",),
    "conclusion": ("orientation",),
}
NOTES_TEMPLATES = {
    "zh": {
        "overview": "先用一句话说明论文要解决的问题，再指出本页主张在整体论证中的位置，然后过渡到研究缺口。",
        "problem": "解释现有方法为何不足以解决该问题，强调缺口带来的具体后果，再引出论文的做法。",
        "method": "按输入、处理和输出讲清方法流程，说明关键设计选择的目的，不展开与主张无关的细节。",
        "results": "先说明实验条件，再解释支撑本页主张的证据；提醒听众该结论只在论文报告的设置内成立。",
        "discussion": "说明本页证据与前文结果的关系，区分已经得到支持的结论和仍需谨慎的解释。",
        "limitations": "明确指出结论的适用边界和尚未验证的情形，并说明这对听众意味着什么。",
        "conclusion": "回到研究问题，总结得到证据支持的结论，最后给出后续可以开展的方向。",
    },
    "en": {
        "overview": "State the research problem in one sentence, show where this claim sits in the argument, and lead into the gap.",
        "problem": "Explain why existing approaches fall short, stress the concrete consequence of the gap, and set up the paper's approach.",
        "method": "Walk through inputs, processing and outputs, justify the key design choices, and skip details unrelated to the claim.",
        "results": "Give the experimental condition first, then the evidence behind the claim; remind the audience it holds only within the reported setup.",
        "discussion": "Relate this evidence to earlier results and separate supported conclusions from interpretations that remain tentative.",
        "limitations": "Name the boundary of validity and the untested cases, and explain what that means for the audience.",
        "conclusion": "Return to the research question, summarise the supported conclusions, and close with directions for follow-up work.",
    },
}


def clean_space(value):
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return re.sub(r"(\d),\s+(\d{3})", r"\1,\2", text)


CAPTION_LABEL = re.compile(r"^(?:fig(?:ure)?\.?|table|图|表)\s*[A-Za-z]?\d+[A-Za-z]?(?:[.-]\d+[A-Za-z]?)*[.:：]?$", re.I)


def split_sentences(value):
    fragments = [clean_space(x) for x in SENTENCE_SPLIT.split(str(value or "")) if clean_space(x)]
    merged = []
    for fragment in fragments:
        # "Figure 1." is a caption label, not a sentence; line wraps can also
        # leave short fragments without terminal punctuation.  Re-attach both.
        if merged and (CAPTION_LABEL.match(merged[-1]) or
                       (len(merged[-1]) < 25 and not merged[-1].endswith((".", "。", "?", "？", "!", "！")))):
            merged[-1] = merged[-1] + " " + fragment
        else:
            merged.append(fragment)
    return merged


def trim_text(value, limit):
    text = clean_space(value)
    if len(text) <= limit:
        return text
    cut = text[:limit]
    boundary = max(cut.rfind(x) for x in (", ", "; ", "，", "；", " "))
    return (cut[:boundary] if boundary > limit * 0.5 else cut).rstrip(" ,;，；") + " …"


def draft_language(constraints, blocks):
    declared = constraints.get("language")
    if declared in {"zh", "en"}:
        return declared
    sample = " ".join(str(b.get("text", "")) for b in blocks[:80] if isinstance(b, dict))
    cjk = len(re.findall(r"[\u4e00-\u9fff]", sample))
    latin = len(re.findall(r"[A-Za-z]", sample))
    return "zh" if cjk > latin * 0.2 else "en"


def paper_title(blocks):
    for block in sorted((b for b in blocks if isinstance(b, dict) and b.get("page") == 1 and b.get("text")),
                        key=lambda b: (b.get("block") if b.get("block") is not None else 0)):
        first = clean_space(str(block["text"]).split("\n")[0])
        if len(first) >= 15:
            return trim_text(first, 120)
    return None


def choose_block(role, candidates, blocks, used, rank_max):
    preferred = ROLE_CUES.get(role, ())

    def score(item):
        cues = set(item.get("cues", []))
        text = str(item.get("text", ""))
        value = 0.0
        if preferred and preferred[0] in cues:
            value += 6
        if cues & set(preferred):
            value += 3
        if re.search(r"(?i)\bconclusion\b|结论", text):
            value += 4 if role == "conclusion" else -3
        if CAPTION_RE.match(text):
            # A bare caption supports a figure, it is not a page claim.
            value -= 6
        elif re.search(r"(?i)^\s*(?:results?|findings|experiments?)\b\s*[:：-]", text) and role in {"results", "discussion"}:
            value += 4
        elif CAPTION_RE.search(text):
            value += 1
        if re.search(r"\d", text):
            value += 2 if role in {"results", "method", "discussion"} else 0
        if item.get("page") == 1 and role not in {"overview", "problem"}:
            value -= 2
        value += 1.0 - (item.get("rank", rank_max) / max(1, rank_max)) * 0.5
        return value

    pool = [c for c in candidates if c.get("locator") not in used and len(clean_space(c.get("text"))) >= 40]
    if not pool:
        pool = [b for b in blocks if isinstance(b, dict) and b.get("locator") and b.get("page")
                and b["locator"] not in used and len(clean_space(b.get("text"))) >= 40
                and not CAPTION_RE.search(str(b.get("text")))]
    if not pool:
        pool = [b for b in blocks if isinstance(b, dict) and b.get("locator") and b.get("page")
                and b["locator"] not in used and 15 <= len(clean_space(b.get("text"))) < 40
                and not CAPTION_RE.search(str(b.get("text")))]
    if not pool:
        return None
    return max(pool, key=score)


def attach_assets(slide, text, assets, attached, page=None):
    used, refs = set(), re.findall(r"(?i)(?:fig(?:ure)?s?\.?|图)\s*([A-Za-z]?\d+)", text)
    tables = re.findall(r"(?i)(?:tables?\.?|表)\s*([A-Za-z]?\d+)", text)
    same_page_ok = slide.get("role") in {"results", "method", "discussion"} and page is not None
    for asset in assets:
        if len(used) >= 2:
            break
        if asset.get("needs_review") or not asset.get("path") or not os.path.isfile(asset["path"]):
            continue
        label = asset.get("label") or ""
        wanted = label in refs if asset.get("kind") == "figure" else label in tables
        # Result/method text usually sits on the page of the figure it discusses;
        # a precisely cropped figure from that page is safe supporting evidence.
        if not wanted and same_page_ok and asset.get("kind") == "figure" and asset.get("page") == page and len(used) == 0:
            wanted = True
        if not wanted and asset.get("locator") != (slide.get("source") or {}).get("locator"):
            continue
        if asset["path"] in attached:
            continue
        slide.setdefault("images", []).append({
            "path": asset["path"], "asset_id": asset.get("id"), "caption": asset.get("caption"),
            "kind": "data", "locator": asset.get("locator"), "source_page": asset.get("page"),
            "crop_box": asset.get("crop_box"), "needs_review": False})
        used.add(asset["path"])
        attached.add(asset["path"])


def build_draft(deck, blocks, candidates, constraints, assets):
    language = draft_language(constraints, blocks)
    used, attached, report = set(), set(), []
    rank_max = max([c.get("rank", 1) for c in candidates] or [1])
    title = paper_title(blocks) or ("论文汇报" if language == "zh" else "Paper briefing")
    audience = constraints.get("audience")
    for slide in deck.get("slides", []):
        if slide.get("op") == "delete":
            continue
        role = slide.get("role", "overview")
        if slide.get("kind") == "title":
            slide.update({"title": title, "subtitle": str(audience) if audience else "",
                          "bullets": [], "notes": "", "source": {}})
            continue
        block = choose_block(role, candidates, blocks, used, rank_max)
        if block is None:
            slide["notes"] = NOTES_TEMPLATES[language].get(role, NOTES_TEMPLATES[language]["overview"])
            report.append({"id": slide.get("id"), "role": role, "status": "no_block_available"})
            continue
        used.add(block["locator"])
        sentences = split_sentences(block.get("text"))
        headline = trim_text(sentences[0], 140) if sentences else trim_text(block.get("text"), 140)
        # "Results:" names a section; the claim starts after it.
        stripped = re.sub(r"^(?:abstract|introduction|background|methods?|results?|findings|experiments?|"
                          r"discussion|limitations?|conclusions?|related work|摘要|引言|方法|结果|实验|讨论|局限|结论)\b\s*[:：\-–—]\s*",
                          "", headline, flags=re.I)
        headline = stripped or headline
        body = [trim_text(x, 300) for x in sentences[1:3]]
        slide["title"] = headline
        slide["bullets"] = body
        slide["notes"] = NOTES_TEMPLATES[language].get(role, NOTES_TEMPLATES[language]["overview"])
        slide["source"] = {"locator": block["locator"], "page": block.get("page"),
                           "quote": " ".join(sentences[:3]) if sentences else clean_space(block.get("text"))}
        attach_assets(slide, " ".join([headline] + body + [slide["source"]["quote"]]), assets, attached, block.get("page"))
        report.append({"id": slide.get("id"), "role": role, "locator": block["locator"],
                       "page": block.get("page"), "images": len(slide.get("images", []))})
    deck.setdefault("meta", {})["draft"] = {
        "generated_by": "pipeline.py draft", "language": language, "review_required": True,
        "note": "Every title/bullet is verbatim source text; rewrite as concise claims and enrich notes before delivery.",
    }
    return deck, report


def cmd_draft(args):
    args.workdir = absolute(args.workdir)
    manifest_path = os.path.join(args.workdir, "manifest.json")
    deck_path = os.path.join(args.workdir, "deck.json")
    try:
        manifest = load_json(manifest_path)
        deck = load_json(deck_path)
        paths = manifest["paths"]
        blocks_data = load_json(paths["blocks"])
        blocks = blocks_data.get("blocks", blocks_data) if isinstance(blocks_data, dict) else blocks_data
        candidates = load_json(paths["evidence_candidates"]).get("candidates", [])
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        emit({"ok": False, "status": "input_error", "next_action": "run prepare first",
              "error": "draft needs readable prepare outputs: %s" % exc})
        return 1
    assets = []
    assets_path = paths.get("assets_manifest")
    if assets_path and os.path.isfile(assets_path):
        try:
            assets = load_json(assets_path).get("items", [])
        except (OSError, ValueError, json.JSONDecodeError):
            assets = []
    for asset in assets:
        match = re.match(r"(?i)(?:fig(?:ure)?\.?|图|tables?\.?|表)\s*([A-Za-z]?\d+)", str(asset.get("caption", "")))
        asset["label"] = match.group(1) if match else ""
    deck, report = build_draft(deck, blocks, candidates, manifest.get("constraints", {}), assets)
    raw_deck = read_text(deck_path)
    placeholders = "待撰写" in raw_deck
    target = deck_path if (placeholders or args.force) else os.path.join(args.workdir, "draft.json")
    write_json(target, deck)
    emit({"ok": True, "status": "drafted" if target == deck_path else "draft_written_beside_authored_deck",
          "next_action": "review the draft as the agent author, then run finish",
          "deck": target, "slides": report, "assets_attached": sum(x.get("images", 0) for x in report),
          "review_required": True})
    return 0


def merged_quality(deck_data, paper, blocks, constraints):
    try:
        audit_report = audit.check(deck_data, blocks)
    except Exception as exc:
        audit_report = {"ok": False, "checks": [], "problems": ["audit execution failed: %s" % exc],
                        "warnings": [], "items": []}
    try:
        checks, problems, warnings = quality.check(
            deck_data, paper,
            max_pages=constraints.get("max_pages") if not constraints.get("slide_count") else None,
            slide_count=constraints.get("slide_count"), blocks=blocks,
        )
    except Exception as exc:
        checks, problems, warnings = [], ["quality execution failed: %s" % exc], []
    audit_checks = []
    for item in audit_report.get("checks", []) or []:
        copied = dict(item)
        copied["check"] = "audit." + str(copied.get("check", "check"))
        audit_checks.append(copied)
    combined = {
        "ok": not problems and not audit_report.get("problems"),
        "checks": checks + audit_checks,
        "problems": list(problems) + ["audit: " + str(x) for x in audit_report.get("problems", [])],
        "warnings": list(warnings) + ["audit: " + str(x) for x in audit_report.get("warnings", [])],
        "audit_items": audit_report.get("items", []),
    }
    return audit_report, combined


def problem_slide(problem, deck_data):
    slides = deck_mod.slides_of(deck_data) if isinstance(deck_data, (dict, list)) else []
    known = {str(slide.get("id")): str(slide.get("id")) for slide in slides if isinstance(slide, dict)}
    prefix = re.match(r"\s*([^:]+):", problem)
    if prefix and prefix.group(1) in known:
        return known[prefix.group(1)]
    for slide_id in known:
        if re.search(r"(?<![A-Za-z0-9_])%s(?![A-Za-z0-9_])" % re.escape(slide_id), problem):
            return slide_id
    page = re.search(r"(?i)\bslide\s+(\d+)", problem)
    if page:
        index = int(page.group(1)) - 1
        active = [s for s in slides if isinstance(s, dict) and s.get("op") != "delete"]
        if 0 <= index < len(active):
            return str(active[index].get("id") or "s%02d" % (index + 1))
    return None


def repair_action(problem):
    lowered = problem.lower()
    if "authoring_placeholder" in lowered or "待撰写" in problem or "empty_title" in lowered:
        return "Run pipeline.py draft to fill every slide with verbatim evidence, or replace the placeholder with case-grounded authoring; retain the role and add required notes/source evidence."
    if "unsupported_number" in lowered:
        return "Remove the unsupported number or link it to an exact source block/quote; use a valid derivation only when every constant is evidenced."
    if "unsupported_derivation" in lowered:
        return "Correct the expression and displayed rounding, and link every input constant to evidence; otherwise remove the derived number."
    if "needs_review" in lowered or "候选图片" in problem:
        return "Inspect the actual asset crop, axis labels, units and caption; replace a bad crop or set needs_review=false only after confirmation."
    if "支撑素材" in problem or "empty_slide" in lowered:
        return "Add the minimum evidence needed for the slide claim: grounded bullets, a reviewed figure, or a native table."
    if "missing notes" in lowered or "缺讲稿" in problem or "缺少讲稿" in problem or "无有效讲稿" in problem:
        return "Write nonempty speaker notes with transitions/conditions rather than repeating bullets."
    if "source.locator" in lowered or "定位符" in problem:
        return "Set a real source.locator from blocks.json and verify any exact quote at that locator."
    if "locator_mismatch" in lowered or "not_found" in lowered or "empty_quote" in lowered:
        return "Copy the quote verbatim from the cited block, or correct the locator; do not paraphrase inside source.quote."
    if "slide_count" in lowered or "页数" in problem:
        return "Adjust slide operations and final page count to the exact count/upper bound; do not silently append starting-deck pages."
    if "duration" in lowered or "时长" in problem:
        return "Reallocate numeric seconds so active slides sum to duration_min * 60."
    if "soffice" in lowered or "office" in lowered or "pdf" in lowered or "png" in lowered:
        return "Provide a working soffice/libreoffice or Windows PowerPoint renderer plus PDF-to-PNG backend and rerun finish; diagnostic previews are not Office verification."
    if "pptx" in lowered or "build" in lowered or "构建" in problem:
        return "Fix the reported PPTX/build issue and rerun finish; retain the partial report and artifact for diagnosis."
    return "Edit deck.json to resolve this exact report item, then rerun finish; do not suppress the check."


def make_repair_plan(path, stage, problems, deck_data, extra_actions=None):
    actions = []
    for problem in problems:
        text = str(problem)
        actions.append({"slide": problem_slide(text, deck_data) if deck_data is not None else None,
                        "problem": text, "action": repair_action(text)})
    for item in extra_actions or []:
        if item not in actions:
            actions.append(item)
    plan = {"ok": False, "stage": stage, "problem_count": len(problems), "actions": actions,
            "next_action": "apply the slide-specific actions and rerun pipeline.py finish"}
    write_json(path, plan)
    return plan


def record_partial_finish(case, outdir, workdir, deck_data, stage, reports, warnings=None):
    result = run_case._existing_or_base(case, outdir)
    clean_transient_exceptions(result)
    result["status"] = status_value(case, "partial" if result.get("case_id") else "input_error")
    # A failed preflight/build must not pair the new content map with stale
    # previews from an earlier deck. Keep the current PPTX only as a clearly
    # marked unverified partial; runtime artifacts remain on disk regardless.
    current_pptx = os.path.join(outdir, "deck.pptx")
    if os.path.isfile(current_pptx) and os.path.getsize(current_pptx) > 0:
        result["editable_source"] = {
            "path": absolute(current_pptx), "format": "pptx",
            "bytes": os.path.getsize(current_pptx), "sha256": sha256(current_pptx),
            "notes": "unverified partial or previous build; current deck has not passed finish",
        }
    else:
        result["editable_source"] = None
    result["export_artifact"] = {"files": [], "office_verified": False,
                                 "note": "cleared because the current deck was not re-rendered and verified"}
    for report_stage, report in reports:
        for problem in (report or {}).get("problems", []) or []:
            item = {"stage": report_stage, "detail": str(problem)}
            if item not in result.setdefault("exceptions", []):
                result["exceptions"].append(item)
    quality_report = next((report for name, report in reports if name == "quality"), None)
    if quality_report:
        result["compliance_checks"] = quality_report.get("checks", []) or []
    if deck_data is not None:
        try:
            result["content_map"], _ = deck_mod.evidence(deck_data)
        except Exception:
            pass
    result["limitations"] = list(dict.fromkeys((result.get("limitations") or []) + list(warnings or [])))
    metadata = result.get("metadata") if isinstance(result.get("metadata"), dict) else {}
    metadata["last_finish_stage"] = stage
    metadata["current_deck_verified"] = False
    result["metadata"] = metadata
    run_case._append_log(result, stage, "finish stopped with persisted reports; no success claimed")
    return run_case._write_atomic(result, outdir, workdir)


def finish_summary(ok, result_path, repair_path, generated, office_verified, status):
    summary = {"ok": bool(ok), "status": status, "next_action": "verified_ok" if ok else "apply_repair_plan",
               "result": result_path, "office_verified": bool(office_verified),
               "generated_files": existing_files(generated)}
    if repair_path:
        summary["repair_plan"] = repair_path
    return summary


def cmd_finish(args):
    args.case = absolute(args.case)
    args.workdir = absolute(args.workdir)
    args.outdir = absolute(args.outdir)
    os.makedirs(args.workdir, exist_ok=True)
    os.makedirs(args.outdir, exist_ok=True)
    manifest_path = os.path.join(args.workdir, "manifest.json")
    deck_path = os.path.join(args.workdir, "deck.json")
    repair_path = os.path.join(args.workdir, "repair_plan.json")
    generated = []
    try:
        manifest = load_json(manifest_path)
        deck_data = load_json(deck_path)
        if not isinstance(manifest, dict) or not isinstance(deck_data, (dict, list)):
            raise ValueError("manifest must be an object and deck must be an object/array")
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        message = "finish needs readable prepare outputs %s and %s: %s" % (manifest_path, deck_path, exc)
        plan = make_repair_plan(repair_path, "input", [message], None)
        result = record_partial_finish(args.case, args.outdir, args.workdir, None, "input",
                                       [("finish", {"problems": [message]})])
        emit(finish_summary(False, result, repair_path, [repair_path, result], False,
                            load_json(result).get("status", "partial")))
        return 1

    paths = manifest.get("paths") if isinstance(manifest.get("paths"), dict) else {}
    blocks_path = paths.get("blocks") or os.path.join(args.workdir, "blocks.json")
    paper_path = paths.get("paper_text") or os.path.join(args.workdir, "paper.txt")
    audit_path = os.path.join(args.workdir, "audit.json")
    quality_path = os.path.join(args.workdir, "quality.json")
    generated.extend([deck_path, manifest_path])
    pre_errors = []
    try:
        blocks_data = load_json(blocks_path)
        blocks = blocks_data.get("blocks", []) if isinstance(blocks_data, dict) else blocks_data
        if not isinstance(blocks, list):
            raise ValueError("blocks JSON does not contain a list")
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        blocks = []
        pre_errors.append("read %s: %s; rerun prepare after fixing the PDF extraction" % (blocks_path, exc))
    try:
        paper = read_text(paper_path)
    except OSError as exc:
        paper = ""
        pre_errors.append("read %s: %s; rerun prepare after fixing the PDF extraction" % (paper_path, exc))

    constraints = manifest.get("constraints") if isinstance(manifest.get("constraints"), dict) else {}
    # Authored deck metadata may resolve an intentionally unresolved prepare choice.
    deck_meta = deck_data.get("meta", {}) if isinstance(deck_data, dict) else {}
    for issue in manifest.get("unresolved", []) or []:
        if not issue.get("blocking_at_finish"):
            continue
        kind = issue.get("kind", "unresolved")
        if kind == "slide_count_unresolved" and (deck_meta.get("slide_count") or deck_meta.get("max_pages")):
            continue
        if kind in {"pptx_role_ambiguous", "template_unresolved", "start_deck_unresolved", "base_mode_unresolved"}:
            if deck_meta.get("template") or deck_meta.get("starting_deck"):
                continue
        pre_errors.append("unresolved prepare choice %s: %s" % (kind, issue.get("detail")))

    audit_report, quality_report = merged_quality(deck_data, paper, blocks, constraints)
    quality_report["problems"] = pre_errors + quality_report["problems"]
    quality_report["ok"] = not quality_report["problems"]
    if isinstance(deck_data, dict) and isinstance(deck_data.get("meta"), dict) and deck_data["meta"].get("draft"):
        quality_report["warnings"].append(
            "deck is still an unreviewed automatic draft (meta.draft present); review it as the author and remove meta.draft")
        quality_report["draft_unreviewed"] = True
    write_json(audit_path, audit_report)
    write_json(quality_path, quality_report)
    generated.extend([audit_path, quality_path])
    if quality_report["problems"]:
        plan = make_repair_plan(repair_path, "preflight", quality_report["problems"], deck_data)
        result = record_partial_finish(args.case, args.outdir, args.workdir, deck_data, "preflight",
                                       [("audit", audit_report), ("quality", quality_report)],
                                       quality_report.get("warnings"))
        generated.extend([repair_path, result])
        emit(finish_summary(False, result, repair_path, generated, False,
                            load_json(result).get("status", "partial")))
        return 1

    # Content map and quote list always come from this exact authored deck.
    content_map_path = os.path.join(args.workdir, "content_map.json")
    quotes_path = os.path.join(args.workdir, "quotes.json")
    evidence_path = os.path.join(args.workdir, "evidence.json")
    content_map, quotes = deck_mod.evidence(deck_data)
    write_json(content_map_path, content_map)
    write_json(quotes_path, quotes)
    generated.extend([content_map_path, quotes_path])
    evidence_report = {"summary": {"total": 0, "found": 0, "exactness": None},
                       "items": [], "skipped": "no quotes in deck"}
    if quotes:
        items = evidence.verify(blocks, quotes)
        found = sum(item.get("status") == "found" for item in items)
        evidence_report = {"summary": {"total": len(items), "found": found,
                                      "exactness": round(found / len(items), 3) if items else None},
                           "items": items}
    write_json(evidence_path, evidence_report)
    generated.append(evidence_path)

    template = manifest.get("template")
    start_deck = manifest.get("start_deck")
    if not template and not start_deck:
        template = deck_meta.get("template")
        start_deck = deck_meta.get("starting_deck")
    pptx_path = os.path.join(args.outdir, "deck.pptx")
    build_path = os.path.join(args.workdir, "build.json")
    try:
        build_report = deck_mod.build(deck_data, pptx_path, template=template, start_deck=start_deck,
                                      ratio=deck_meta.get("ratio") or "16:9", notes=True)
        if os.path.isfile(pptx_path):
            check_problems, check_notes = deck_mod.check(pptx_path, deck_data)
            build_report.setdefault("problems", []).extend(check_problems)
            build_report["check_notes"] = check_notes
        build_report["ok"] = not build_report.get("problems") and os.path.isfile(pptx_path)
    except Exception as exc:
        build_report = {"ok": False, "engine": None, "out": pptx_path,
                        "problems": ["build execution failed: %s" % exc], "warnings": []}
    write_json(build_path, build_report)
    generated.append(build_path)
    if os.path.isfile(pptx_path):
        generated.append(pptx_path)

    evidence_problems = []
    for item in evidence_report.get("items", []):
        if item.get("status") != "found":
            evidence_problems.append("evidence %s: %s at %s" %
                                     (item.get("id"), item.get("status"), item.get("locator")))
    if build_report.get("problems") or evidence_problems:
        if evidence_problems:
            quality_report["problems"].extend(evidence_problems)
            quality_report["ok"] = False
            write_json(quality_path, quality_report)
        problems = list(build_report.get("problems", [])) + evidence_problems
        make_repair_plan(repair_path, "build/evidence", problems, deck_data)
        reports = [("build", build_report), ("quality", quality_report)]
        if evidence_problems:
            reports.append(("evidence", {"problems": evidence_problems}))
        result = record_partial_finish(args.case, args.outdir, args.workdir, deck_data, "build/evidence",
                                       reports, build_report.get("warnings"))
        generated.extend([repair_path, result])
        emit(finish_summary(False, result, repair_path, generated, False,
                            load_json(result).get("status", "partial")))
        return 1

    preview_dir = os.path.join(args.outdir, "preview")
    render_path = os.path.join(args.workdir, "render.json")
    try:
        office_report = render.office(pptx_path, preview_dir, want_png=True, want_pdf=True, dpi=150)
    except Exception as exc:
        office_report = {"engine": "soffice", "office_verified": False, "files": [],
                         "problems": ["office render execution failed: %s" % exc], "warnings": []}
    write_json(render_path, office_report)
    generated.append(render_path)
    generated.extend(office_report.get("files", []) or [])
    final_render_path = render_path
    final_render = office_report

    if not office_report.get("office_verified") and args.diagnostic:
        diagnostic_dir = os.path.join(args.outdir, "diagnostic")
        diagnostic_path = os.path.join(args.workdir, "diagnostic_render.json")
        try:
            diagnostic = render.preview(deck_path, diagnostic_dir, want_png=True, dpi=150)
        except Exception as exc:
            diagnostic = {"engine": "matplotlib-spec-preview", "office_verified": False, "files": [],
                          "problems": ["diagnostic preview execution failed: %s" % exc], "warnings": []}
        # Office failure remains visible. Diagnostic PDF/PNG may be delivered only
        # as partial artifacts with office_verified=false.
        diagnostic["office_verified"] = False
        diagnostic["office_report"] = render_path
        diagnostic["office_problems"] = list(office_report.get("problems", []) or [])
        diagnostic["problems"] = list(office_report.get("problems", []) or []) + list(diagnostic.get("problems", []) or [])
        diagnostic["pptx_pages"] = office_report.get("pptx_pages")
        diagnostic["png_pages"] = len([x for x in diagnostic.get("files", []) if str(x).lower().endswith(".png")])
        diagnostic["dpi"] = 150
        diagnostic["input_sha256"] = office_report.get("input_sha256")
        write_json(diagnostic_path, diagnostic)
        generated.extend([diagnostic_path] + (diagnostic.get("files", []) or []))
        final_render_path, final_render = diagnostic_path, diagnostic

    # Remove only stale machine-generated exceptions; actual files are retained.
    try:
        previous = run_case._existing_or_base(args.case, args.outdir)
        clean_transient_exceptions(previous)
        run_case._write_atomic(previous, args.outdir, args.workdir)
        finalize_args = argparse.Namespace(
            case=args.case, deck=deck_path, pptx=pptx_path, build_report=build_path,
            render_report=final_render_path, quality_report=quality_path,
            evidence_report=evidence_path if quotes else None, outdir=args.outdir, workdir=args.workdir,
        )
        call_captured(run_case.do_finalize, finalize_args)
    except Exception as exc:
        message = "run_case.py finalize failed: %s" % exc
        make_repair_plan(repair_path, "finalize", [message], deck_data)
        result = record_partial_finish(args.case, args.outdir, args.workdir, deck_data, "finalize",
                                       [("finish", {"problems": [message]})])
        generated.extend([repair_path, result])
        emit(finish_summary(False, result, repair_path, generated,
                            bool(final_render.get("office_verified")), load_json(result).get("status", "partial")))
        return 1

    result_path = os.path.join(args.outdir, "result.json")
    result = load_json(result_path)
    required, enum, contract_notes = contract.load_contract(args.case, None)
    contract_problems, check_notes = contract.check_result(
        result, required, enum, base_dir=args.outdir, expected_case_id=contract.find_case_id(args.case))
    contract_path = os.path.join(args.workdir, "contract.json")
    write_json(contract_path, {"ok": not contract_problems, "problems": contract_problems,
                               "notes": contract_notes + check_notes, "required": required, "status_enum": enum})
    generated.append(contract_path)

    canonical_status = contract.resolve_status(result.get("status"), enum)
    verified_ok = (canonical_status == "ok" and not contract_problems and not result.get("exceptions")
                   and bool(build_report.get("ok")) and bool(final_render.get("office_verified")))
    if not verified_ok:
        if canonical_status == "ok":
            result["status"] = status_value(args.case, "partial")
        for problem in contract_problems:
            item = {"stage": "contract", "detail": problem}
            if item not in result.setdefault("exceptions", []):
                result["exceptions"].append(item)
        if not final_render.get("office_verified") and not any(
                isinstance(x, dict) and x.get("stage") == "render" for x in result.get("exceptions", [])):
            result.setdefault("exceptions", []).append(
                {"stage": "render", "detail": "Office rendering is not verified; diagnostic output cannot be status=ok"})
        result["status"] = status_value(args.case, "partial")
        run_case._write_atomic(result, args.outdir, args.workdir)
        # The first check above follows run_case.finalize as required.  Since a
        # failed verification may downgrade/append exceptions, persist a second
        # check that describes the actual final result.json as well.
        final_contract_problems, final_check_notes = contract.check_result(
            result, required, enum, base_dir=args.outdir, expected_case_id=contract.find_case_id(args.case))
        write_json(contract_path, {"ok": not final_contract_problems, "problems": final_contract_problems,
                                   "notes": contract_notes + final_check_notes,
                                   "required": required, "status_enum": enum})
        problems = list(final_contract_problems)
        problems.extend(str(x.get("detail")) for x in result.get("exceptions", []) if isinstance(x, dict))
        if not problems:
            problems.append("result is not a fully verified ok result")
        make_repair_plan(repair_path, "finalize/render", list(dict.fromkeys(problems)), deck_data)
        generated.append(repair_path)
    generated.append(result_path)
    emit(finish_summary(verified_ok, result_path, None if verified_ok else repair_path, generated,
                        bool(final_render.get("office_verified")), result.get("status")))
    return 0 if verified_ok else 1


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    prepare = sub.add_parser("prepare", help="inventory, extract, inspect, and scaffold for agent authoring")
    prepare.add_argument("--case", default="/input/case.json")
    prepare.add_argument("--input-dir", default="/input")
    prepare.add_argument("--paper")
    prepare.add_argument("--template")
    prepare.add_argument("--start-deck")
    prepare.add_argument("--workdir", default="/app/work")
    prepare.add_argument("--outdir", default="/app/output")
    prepare.add_argument("--force", action="store_true", help="replace an existing deck.json with placeholders")
    prepare.set_defaults(function=cmd_prepare)

    draft = sub.add_parser("draft", help="write an evidence-grounded first-pass deck from extracted text")
    draft.add_argument("--case", default="/input/case.json", help="accepted for a uniform command interface")
    draft.add_argument("--workdir", default="/app/work")
    draft.add_argument("--outdir", default="/app/output", help="accepted for a uniform command interface")
    draft.add_argument("--force", action="store_true", help="overwrite deck.json even when it is already authored")
    draft.set_defaults(function=cmd_draft)

    finish = sub.add_parser("finish", help="audit, build, verify, render, and finalize an authored deck")
    finish.add_argument("--case", default="/input/case.json")
    finish.add_argument("--workdir", default="/app/work")
    finish.add_argument("--outdir", default="/app/output")
    finish.add_argument("--diagnostic", action="store_true", help="on Office failure, add a non-verifying spec preview")
    finish.set_defaults(function=cmd_finish)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return args.function(args)
    except Exception as exc:  # last-resort actionable error; normal failures persist reports above
        workdir = absolute(getattr(args, "workdir", "/app/work"))
        outdir = absolute(getattr(args, "outdir", "/app/output"))
        case = absolute(getattr(args, "case", "/input/case.json"))
        message = "%s failed unexpectedly: %s: %s" % (args.command, exc.__class__.__name__, exc)
        try:
            os.makedirs(workdir, exist_ok=True)
            error_path = os.path.join(workdir, "pipeline-error.json")
            write_json(error_path, {"ok": False, "stage": args.command, "error": message})
            if args.command == "finish":
                result = record_partial_finish(case, outdir, workdir, None, args.command,
                                               [("finish", {"problems": [message]})])
            elif args.command == "prepare":
                result = update_prepare_result(case, outdir, workdir, [], message)
            else:
                result = None
            emit({"ok": False, "status": "input_error" if args.command == "prepare" else "partial",
                  "next_action": "fix the reported pipeline error", "error": message,
                  "result": result, "generated_files": existing_files([error_path, result])})
        except Exception:
            emit({"ok": False, "next_action": "fix the reported pipeline error", "error": message})
        return 1


if __name__ == "__main__":
    sys.exit(main())
