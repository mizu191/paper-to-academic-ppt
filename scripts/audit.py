#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deterministic scientific-content audit for a deck spec and PDF text blocks.

Usage: python audit.py check deck.json blocks.json [--out audit.json] [--json]
Only Python's standard library is used. In particular, derivations are evaluated
by a small AST interpreter, never by Python eval/exec.
"""
import argparse
import ast
from decimal import Decimal, DecimalException, localcontext
import json
import math
import re
import sys

OPTIONAL_KINDS = {"title", "section", "thankyou"}
EDIT_OPS = {"keep", "edit", "replace", "insert", "delete"}
PLACEHOLDER_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:TODO|TBD|PLACEHOLDER)(?![A-Za-z0-9_])"
    r"|lorem\s+ipsum|[\[【]\s*待撰写|待撰写",
    re.I,
)
P_LOCATOR_RE = re.compile(r"^p\d+b\d+$", re.I)
NUMBER_RE = re.compile(
    r"(?<![A-Za-z0-9_.])[+-]?(?:"
    r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?|\.[0-9]+"
    r")(?:[eE][+-]?[0-9]+)?\s*[%％]?(?![0-9_])"
)
REF_RE = re.compile(
    r"(?:\b(?:fig(?:ure)?s?\.?|tables?)\s*|[图表]\s*)"
    r"[A-Za-z]?[0-9]+(?:\.[0-9]+)*[A-Za-z]?"
    r"(?:\s*(?:,|、|and|or|和|或|[-–—~～])\s*"
    r"[A-Za-z]?[0-9]+(?:\.[0-9]+)*[A-Za-z]?)*",
    re.I,
)
PAGE_REF_RE = re.compile(
    r"\bp\d+b\d+\b"
    r"|\bp{1,2}\.?\s*[0-9]+(?:\s*[-–—]\s*[0-9]+)?"
    r"|\b(?:page|pages|slide|slides)\s*[0-9]+(?:\s*[-–—]\s*[0-9]+)?"
    r"|第\s*[0-9]+\s*页",
    re.I,
)


def _norm_text(value):
    return re.sub(r"\s+", "", value or "")


def _sid(slide, index):
    return str(slide.get("id") or "s%d" % (index + 1))


def _text(value):
    return value if isinstance(value, str) else ("" if value is None else str(value))


def _block_page(block, page):
    return page is not None and block.get("page") == page


def _locator_kind(locator):
    """Return (figure|table, label) for a Fig./Table locator."""
    compact = re.sub(r"\s+", "", _text(locator))
    match = re.fullmatch(
        r"(?:fig(?:ure)?s?\.?|图)([A-Za-z]?[0-9]+(?:\.[0-9]+)*[A-Za-z]?)",
        compact,
        re.I,
    )
    if match:
        return "figure", match.group(1)
    match = re.fullmatch(
        r"(?:tables?\.?|表)([A-Za-z]?[0-9]+(?:\.[0-9]+)*[A-Za-z]?)",
        compact,
        re.I,
    )
    if match:
        return "table", match.group(1)
    return None, None


def _caption_match(block, kind, label):
    block_kind, block_label = _locator_kind(block.get("locator"))
    if block_kind == kind and block_label and block_label.lower() == label.lower():
        return True
    if kind == "figure":
        prefix = r"(?:fig(?:ure)?s?\.?\s*|图\s*)"
    else:
        prefix = r"(?:tables?\.?\s*|表\s*)"
    pattern = prefix + re.escape(label) + r"(?![A-Za-z0-9.])"
    return re.search(pattern, _text(block.get("text")), re.I) is not None


def _unique_blocks(groups):
    seen, result = set(), []
    for group in groups:
        for block in group:
            key = id(block)
            if key not in seen:
                seen.add(key)
                result.append(block)
    return result


def _caption_and_page_blocks(blocks, source):
    kind, label = _locator_kind(source.get("locator"))
    captions = []
    if kind:
        captions = [b for b in blocks if _caption_match(b, kind, label)]
    pages = {source.get("page")} if source.get("page") is not None else set()
    pages.update(b.get("page") for b in captions if b.get("page") is not None)
    page_blocks = [b for b in blocks if b.get("page") in pages]
    return _unique_blocks([captions, page_blocks])


def _numbers(value):
    """Extract normalized Decimals after removing non-data numeric references."""
    masked = _text(value).replace("−", "-")
    masked = REF_RE.sub(" ", masked)
    masked = PAGE_REF_RE.sub(" ", masked)
    found = []
    for match in NUMBER_RE.finditer(masked):
        raw = match.group(0).strip()
        normalized = re.sub(r"\s+", "", raw).replace(",", "").replace("％", "%")
        normalized = normalized.rstrip("%")
        try:
            number = Decimal(normalized)
        except DecimalException:
            continue
        if number.is_finite():
            found.append((raw, number))
    return found


def _decimal_string(value):
    if value == 0:
        return "0"
    normalized = value.normalize()
    # Fixed notation is easier to audit; retain scientific notation for extremes.
    if -1000 <= normalized.adjusted() <= 1000:
        return format(normalized, "f")
    return str(normalized)


def _authoring_fields(slide):
    for field in ("title", "subtitle", "notes", "uncertainty"):
        yield field, _text(slide.get(field))
    for i, value in enumerate(slide.get("bullets") or []):
        yield "bullets[%d]" % i, _text(value)
    for i, claim in enumerate(slide.get("claims") or []):
        if isinstance(claim, dict):
            yield "claims[%d].text" % i, _text(claim.get("text"))
    table = slide.get("table")
    if isinstance(table, dict):
        for i, value in enumerate(table.get("headers") or []):
            yield "table.headers[%d]" % i, _text(value)
        for r, row in enumerate(table.get("rows") or []):
            for c, value in enumerate(row or []):
                yield "table.rows[%d][%d]" % (r, c), _text(value)


def _notes_key(value):
    value = re.sub(r"(?m)^\s*(?:[-*•]|[0-9]+[.)])\s+", "", _text(value))
    return re.sub(r"\s+", "", value)


def _valid_seconds(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(float(value)))


def _verify_quote(source, blocks, by_locator):
    quote = _text(source.get("quote"))
    normalized = _norm_text(quote)
    if not normalized:
        return None
    locator = _text(source.get("locator")).strip()
    hits = [b for b in blocks if normalized in _norm_text(_text(b.get("text")))]
    exact = by_locator.get(locator, []) if locator else []

    if P_LOCATOR_RE.fullmatch(locator):
        if any(normalized in _norm_text(_text(b.get("text"))) for b in exact):
            return "found", None
        if exact and hits:
            return "locator_mismatch", _text(hits[0].get("locator"))
        return "not_found", _text(hits[0].get("locator")) if hits else None

    kind, _ = _locator_kind(locator)
    if kind:
        candidates = _caption_and_page_blocks(blocks, source)
    elif exact:
        candidates = exact
    else:
        candidates = [b for b in blocks if _block_page(b, source.get("page"))]
    if any(normalized in _norm_text(_text(b.get("text"))) for b in candidates):
        return "found", None
    if hits and (exact or kind or not locator):
        return "locator_mismatch", _text(hits[0].get("locator"))
    return "not_found", _text(hits[0].get("locator")) if hits else None


def _add_reference_evidence(reference, blocks, by_locator, evidence):
    locator = _text(reference.get("locator")).strip()
    exact = by_locator.get(locator, []) if locator else []
    kind, _ = _locator_kind(locator)
    if kind:
        selected = _caption_and_page_blocks(blocks, reference)
    elif P_LOCATOR_RE.fullmatch(locator):
        page = [b for b in blocks if _block_page(b, reference.get("page"))]
        selected = _unique_blocks([exact, page])
    elif exact:
        selected = exact
    else:
        selected = [b for b in blocks if _block_page(b, reference.get("page"))]
    for block in selected:
        label = _text(block.get("locator")) or "page:%s" % block.get("page")
        evidence.append((_text(block.get("text")), "text", "block:" + label))


def _evidence_index(slide, blocks, by_locator):
    source = slide.get("source") if isinstance(slide.get("source"), dict) else {}
    evidence = []
    if _text(source.get("quote")).strip():
        evidence.append((_text(source.get("quote")), "text", "source.quote"))
    _add_reference_evidence(source, blocks, by_locator, evidence)
    claims = slide.get("claims") or []
    for i, claim in enumerate(claims):
        if not isinstance(claim, dict):
            continue
        if _text(claim.get("quote")).strip():
            evidence.append((_text(claim.get("quote")), "text", "claims[%d].quote" % i))
        _add_reference_evidence(claim, blocks, by_locator, evidence)
    if _text(source.get("transcription")).strip():
        evidence.append((_text(source.get("transcription")), "visual_transcription",
                         "source.transcription"))
    indexed = []
    for text, mode, label in evidence:
        for _, value in _numbers(text):
            indexed.append((value, mode, label))
    return indexed


def _constant(node, expression):
    segment = ast.get_source_segment(expression, node) or str(node.value)
    return Decimal(segment.replace("_", ""))


def _evaluate_node(node, expression):
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise ValueError("only numeric constants are allowed")
        return _constant(node, expression)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        value = _evaluate_node(node.operand, expression)
        return value if isinstance(node.op, ast.UAdd) else -value
    if isinstance(node, ast.BinOp) and isinstance(
            node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
        left = _evaluate_node(node.left, expression)
        right = _evaluate_node(node.right, expression)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        return left / right
    raise ValueError("only +, -, *, /, parentheses, and numeric constants are allowed")


def _collect_constants(node, expression, output, negative=False):
    if isinstance(node, ast.Constant):
        value = _constant(node, expression)
        output.append(-value if negative else value)
        return
    if isinstance(node, ast.UnaryOp):
        if isinstance(node.operand, ast.Constant):
            _collect_constants(node.operand, expression, output,
                               negative != isinstance(node.op, ast.USub))
        else:
            _collect_constants(node.operand, expression, output)
        return
    if isinstance(node, ast.BinOp):
        _collect_constants(node.left, expression, output)
        _collect_constants(node.right, expression, output)


def _derivation_info(derivation, evidence):
    expression = derivation.get("expression") if isinstance(derivation, dict) else None
    expression = _text(expression).strip()
    info = {"expression": expression, "result": None, "error": None}
    if not expression:
        info["error"] = "missing derivation.expression"
        return info
    if len(expression) > 2000:
        info["error"] = "expression is too long"
        return info
    try:
        tree = ast.parse(expression, mode="eval")
        if len(list(ast.walk(tree))) > 200:
            raise ValueError("expression is too complex")
        with localcontext() as context:
            context.prec = 50
            result = _evaluate_node(tree.body, expression)
            if not result.is_finite():
                raise ValueError("result is not finite")
            constants = []
            _collect_constants(tree.body, expression, constants)
        info["result"] = result
        missing = [value for value in constants
                   if not any(value == candidate for candidate, _, _ in evidence)]
        if missing:
            info["error"] = "unsupported constant(s): %s" % ", ".join(
                _decimal_string(value) for value in missing)
    except (SyntaxError, ValueError, TypeError, ArithmeticError, DecimalException) as exc:
        info["error"] = str(exc) or exc.__class__.__name__
    return info


def _matches_derived(displayed, result):
    """Allow rounding to half of the displayed value's last decimal place."""
    try:
        quantum = Decimal(1).scaleb(displayed.as_tuple().exponent)
        return abs(result - displayed) <= abs(quantum) * Decimal("0.5")
    except (ArithmeticError, DecimalException):
        return False


def _numeric_audit(slide, sid, blocks, by_locator):
    occurrences = []
    for field in ("title", "subtitle", "notes"):
        for raw, value in _numbers(slide.get(field)):
            occurrences.append((field, raw, value))
    for i, bullet in enumerate(slide.get("bullets") or []):
        for raw, value in _numbers(bullet):
            occurrences.append(("bullets[%d]" % i, raw, value))
    for i, claim in enumerate(slide.get("claims") or []):
        if isinstance(claim, dict):
            for raw, value in _numbers(claim.get("text")):
                occurrences.append(("claims[%d].text" % i, raw, value))
    table = slide.get("table")
    if isinstance(table, dict):
        for r, row in enumerate(table.get("rows") or []):
            for c, cell in enumerate(row or []):
                for raw, value in _numbers(cell):
                    occurrences.append(("table.rows[%d][%d]" % (r, c), raw, value))

    evidence = _evidence_index(slide, blocks, by_locator)
    has_derivation = slide.get("derivation") is not None
    derivation = _derivation_info(slide.get("derivation"), evidence) if has_derivation else None
    items, problems = [], []
    derivation_failed = False
    for field, raw, displayed in occurrences:
        item = {
            "type": "number", "slide_id": sid, "field": field, "value": raw,
            "normalized_value": _decimal_string(displayed), "supported": False,
        }
        direct = next((entry for entry in evidence if entry[0] == displayed), None)
        if direct:
            item.update({"supported": True, "mode": direct[1],
                         "verification": direct[1], "verification_mode": direct[1],
                         "evidence": direct[2]})
        elif has_derivation:
            item.update({"mode": "derived", "verification": "derived",
                         "verification_mode": "derived",
                         "expression": derivation["expression"]})
            if derivation["result"] is not None:
                item["derived_result"] = _decimal_string(derivation["result"])
            if derivation["error"] is None and _matches_derived(displayed, derivation["result"]):
                item["supported"] = True
            else:
                reason = derivation["error"] or "displayed result does not match evaluated expression"
                item["error"] = reason
                problems.append("%s: unsupported_derivation %s in %s (%s)" %
                                (sid, raw, field, reason))
                derivation_failed = True
        else:
            item.update({"mode": "unsupported", "verification": "unsupported",
                         "verification_mode": "unsupported"})
            problems.append("%s: unsupported_number %s in %s; add linked evidence or a valid derivation" %
                            (sid, raw, field))
        items.append(item)
    if has_derivation and derivation["error"] and not derivation_failed:
        problems.append("%s: unsupported_derivation %s (%s)" %
                        (sid, derivation["expression"] or "?", derivation["error"]))
    return items, problems


def check(deck, blocks):
    """Return {ok, checks, problems, warnings, items} without raising on bad content."""
    checks, problems, warnings, items = [], [], [], []
    if isinstance(blocks, dict) and isinstance(blocks.get("blocks"), list):
        blocks = blocks["blocks"]
    if not isinstance(blocks, list):
        blocks = []
        problems.append("blocks.json must be a list or an object containing a blocks list")
    blocks = [b for b in blocks if isinstance(b, dict)]
    by_locator = {}
    for block in blocks:
        locator = _text(block.get("locator"))
        if locator:
            by_locator.setdefault(locator, []).append(block)

    slides = deck.get("slides") if isinstance(deck, dict) else None
    if not isinstance(slides, list) or not slides:
        return {"ok": False, "checks": checks,
                "problems": problems + ["deck.slides must be a nonempty array"],
                "warnings": warnings, "items": items}
    slides = [s if isinstance(s, dict) else {} for s in slides]
    meta = deck.get("meta") if isinstance(deck.get("meta"), dict) else {}

    ids = [_text(s.get("id")) for s in slides]
    duplicates = sorted({value for value in ids if value and ids.count(value) > 1})
    for value in duplicates:
        problems.append("duplicate_id %s occurs %d times" % (value, ids.count(value)))
    checks.append({"check": "duplicate_ids", "duplicates": duplicates, "pass": not duplicates})

    active = [(i, s) for i, s in enumerate(slides) if s.get("op") != "delete"]
    is_new = not meta.get("starting_deck") and not any(s.get("op") in EDIT_OPS for s in slides)
    exact = meta.get("slide_count")
    if is_new and exact is not None:
        try:
            count_ok = len(slides) == int(exact)
        except (TypeError, ValueError):
            count_ok = False
        checks.append({"check": "slide_count", "actual": len(slides),
                       "expected": exact, "pass": count_ok})
        if not count_ok:
            problems.append("slide_count mismatch: deck has %d slides, expected %s" %
                            (len(slides), exact))

    placeholder_ids = []
    for i, slide in active:
        sid = _sid(slide, i)
        if not _text(slide.get("title")).strip():
            placeholder_ids.append(sid)
            problems.append("%s: empty_title on a non-delete slide" % sid)
        for field, value in _authoring_fields(slide):
            match = PLACEHOLDER_RE.search(value)
            if match:
                placeholder_ids.append(sid)
                problems.append("%s: authoring_placeholder %r in %s" %
                                (sid, match.group(0), field))
    checks.append({"check": "authoring_placeholders_and_titles",
                   "slides": sorted(set(placeholder_ids)), "pass": not placeholder_ids})

    content = [(i, s) for i, s in active
               if s.get("kind", "content") not in OPTIONAL_KINDS and s.get("op") != "keep"]
    notes_ok = source_ok = 0
    for i, slide in content:
        sid = _sid(slide, i)
        notes = _text(slide.get("notes")).strip()
        source = slide.get("source") if isinstance(slide.get("source"), dict) else {}
        if notes:
            notes_ok += 1
        else:
            problems.append("%s: missing notes on non-optional content page" % sid)
        if _text(source.get("locator")).strip():
            source_ok += 1
        else:
            problems.append("%s: missing source.locator on non-optional content page" % sid)
        bullets = slide.get("bullets") or []
        if notes and bullets and _notes_key(notes) == _notes_key("".join(_text(b) for b in bullets)):
            warnings.append("%s: notes_repeat_bullets; add transitions, emphasis, conditions, or limitations" % sid)
    checks.append({"check": "notes_and_source_coverage", "notes": notes_ok,
                   "sources": source_ok, "total": len(content),
                   "pass": notes_ok == source_ok == len(content)})

    duration = meta.get("duration_min")
    seconds = [s.get("seconds") for _, s in active]
    if duration is not None:
        if active and all(_valid_seconds(value) for value in seconds) and _valid_seconds(duration):
            total = sum(seconds)
            target = float(duration) * 60.0
            tolerance = abs(target) * 0.10
            duration_ok = abs(float(total) - target) <= tolerance + 1e-9
            checks.append({"check": "duration_total", "seconds": total,
                           "target_seconds": target, "tolerance_seconds": tolerance,
                           "pass": duration_ok})
            if not duration_ok:
                problems.append("duration_mismatch: seconds total %s, target %.0f (10%% tolerance)" %
                                (total, target))
        else:
            warnings.append("duration_total not checked because duration/seconds are incomplete or invalid")

    quote_details = []
    for i, slide in active:
        source = slide.get("source") if isinstance(slide.get("source"), dict) else {}
        if not _text(source.get("quote")).strip():
            continue
        sid = _sid(slide, i)
        status, other = _verify_quote(source, blocks, by_locator)
        detail = {"slide_id": sid, "status": status,
                  "locator": _text(source.get("locator"))}
        if other:
            detail["other_locator"] = other
        quote_details.append(detail)
        if status == "locator_mismatch":
            problems.append("%s: locator_mismatch source.quote at %s; quote occurs at %s" %
                            (sid, detail["locator"] or "?", other))
        elif status != "found":
            problems.append("%s: not_found source.quote at %s; normalized quote is absent" %
                            (sid, detail["locator"] or "?"))
    checks.append({"check": "source_quotes", "total": len(quote_details),
                   "items": quote_details,
                   "pass": all(x["status"] == "found" for x in quote_details)})

    for i, slide in active:
        # Cover/thank-you pages may contain model names or presentation years;
        # they are not numerical result claims and need no fabricated source page.
        if slide.get("kind", "content") in OPTIONAL_KINDS:
            continue
        numeric_items, numeric_problems = _numeric_audit(slide, _sid(slide, i), blocks, by_locator)
        items.extend(numeric_items)
        problems.extend(numeric_problems)
    checks.append({"check": "numeric_fidelity", "total": len(items),
                   "supported": sum(bool(x.get("supported")) for x in items),
                   "pass": all(x.get("supported") for x in items)})
    checks.append({"check": "derivations",
                   "pass": not any("unsupported_derivation" in p for p in problems)})
    return {"ok": not problems, "checks": checks, "problems": problems,
            "warnings": warnings, "items": items}


def _load_json(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["check"])
    parser.add_argument("deck")
    parser.add_argument("blocks")
    parser.add_argument("--out")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        deck = _load_json(args.deck)
        blocks = _load_json(args.blocks)
        report = check(deck, blocks)
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
        report = {"ok": False, "checks": [], "problems": ["input_error: %s" % exc],
                  "warnings": [], "items": []}
    if args.out:
        try:
            with open(args.out, "w", encoding="utf-8") as handle:
                json.dump(report, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
        except OSError as exc:
            report["ok"] = False
            report["problems"].append("output_error: %s" % exc)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("ok" if report["ok"] else "failed")
        for problem in report["problems"]:
            print("problem: " + problem)
        for warning in report["warnings"]:
            print("warning: " + warning)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
