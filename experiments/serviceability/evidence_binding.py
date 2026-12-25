"""Run an offline Phase 4 benchmark over frozen, manually annotated cases."""

import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import platform
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]
UNITS = {
    "fen": ("CNY", 1),
    "yuan": ("CNY", 100),
    "s": ("duration", 1),
    "min": ("duration", 60),
    "cm": ("length", 1),
    "m": ("length", 100),
    "sim_s": ("instant", 1),
    "ratio": ("share", 100),
    "percent": ("share", 1),
    "pp": ("share_change", 1),
}


def fingerprint(path):
    return sha256(path.read_bytes()).hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def read_sources(spec):
    sources = {}
    for name, entry in spec["sources"].items():
        path = ROOT / entry["path"]
        if fingerprint(path) != entry["sha256"]:
            raise ValueError(f"Frozen source changed: {path}")
        payload = path.read_text(encoding="utf-8")
        if path.suffix == ".jsonl":
            sources[name] = [json.loads(line) for line in payload.splitlines() if line]
        else:
            sources[name] = json.loads(payload)
    return sources


def pick(record, selector):
    for part in selector.split("/"):
        if part == "#":
            record = len(record)
        else:
            record = record[int(part)] if isinstance(record, list) else record[part]
    return record


def normalize(value, unit):
    if unit in UNITS:
        dimension, multiplier = UNITS[unit]
        return dimension, Decimal(str(value)) * multiplier
    return unit, type(value).__name__, value


def matches_fact(claim, fact):
    return (
        claim["key"] == fact["key"]
        and normalize(claim["value"], claim["unit"]) == normalize(fact["value"], fact["unit"])
    )


def candidate_key(parts):
    world, entity, predicate, observed_at = parts
    return (world, entity, predicate, observed_at)


def read_facts(spec, sources):
    facts = {}
    for ref, origin, selector, world, entity, predicate, at, unit in spec["facts"]:
        if ref in facts:
            raise ValueError(f"Duplicate reference: {ref}")
        facts[ref] = {
            "key": candidate_key((world, entity, predicate, at)),
            "unit": unit,
            "value": pick(sources[origin], selector),
            "source": origin,
            "path": selector,
        }
    return facts


def first_value(rule, facts):
    inputs = [facts[ref]["value"] for ref in rule["refs"]]
    operation = rule["operation"]
    if operation == "difference":
        return inputs[0] - inputs[1]
    if operation == "when_equal":
        return rule["result"] if inputs == rule["when"] else None
    if operation == "negative_width":
        return rule["result"] if all(value < 0 for value in inputs) else None
    raise ValueError(f"Unknown template operation: {operation}")


def read_templates(spec, facts):
    templates = {}
    for ref in spec["direct_templates"]:
        claim = facts[ref]
        templates[claim["key"]] = {**claim, "refs": [ref]}
    for rule in spec["templates"]:
        value = first_value(rule, facts)
        if value is not None:
            key = candidate_key(rule["key"])
            if key in templates:
                raise ValueError(f"Duplicate template: {key}")
            templates[key] = {"key": key, "value": value, "unit": rule["unit"], "refs": rule["refs"]}
    return templates


def evidence_by_presence(claim, facts, tokens):
    group = claim["key"][0].split(":")[0]
    facts = [fact for fact in facts.values() if fact["key"][0].split(":")[0] == group]
    values = [fact["value"] for fact in facts] + tokens.get(group, [])
    value = claim["value"]
    return any(type(value) is type(current) and value == current for current in values)


def evidence_by_binding(claim, facts):
    cited = [facts.get(ref) for ref in claim["refs"]]
    return bool(cited) and all(fact is not None and matches_fact(claim, fact) for fact in cited)


def evidence_by_template(claim, templates):
    answer = templates.get(claim["key"])
    return (
        answer is not None
        and claim["unit"] == answer["unit"]
        and normalize(claim["value"], claim["unit"]) == normalize(answer["value"], answer["unit"])
        and set(claim["refs"]) == set(answer["refs"])
    )


def tally(cases, methods):
    output = {}
    for method in methods:
        counts = Counter()
        by_family = {}
        errors = []
        for case in cases:
            expected = case["expected"]
            actual = case["verdicts"][method]
            kind = ("TP" if actual else "FN") if expected else ("FP" if actual else "TN")
            counts[kind] += 1
            by_family.setdefault(case["family"], Counter())[kind] += 1
            if kind in {"FP", "FN"}:
                errors.append({"id": case["id"], "type": kind, "family": case["family"]})
        output[method] = {
            "counts": {key: counts[key] for key in ("TP", "FP", "FN", "TN")},
            "correct": counts["TP"] + counts["TN"],
            "total": len(cases),
            "false_accept": [counts["FP"], counts["FP"] + counts["TN"]],
            "false_reject": [counts["FN"], counts["FN"] + counts["TP"]],
            "by_family": by_family,
            "errors": errors,
        }
    return output


def compare_claims(spec, labels, facts, templates):
    methods = ("presence", "binding", "template")
    output = []
    for case_id, family, world, entity, predicate, at, unit, value, refs in spec["claims"]:
        case = {
            "id": case_id,
            "family": family,
            "key": candidate_key((world, entity, predicate, at)),
            "unit": unit,
            "value": value,
            "refs": refs,
        }
        expected, rationale = labels.pop(case_id)
        case.update(
            expected=expected,
            rationale=rationale,
            verdicts={
                "presence": evidence_by_presence(case, facts, spec["presence_tokens"]),
                "binding": evidence_by_binding(case, facts),
                "template": evidence_by_template(case, templates),
            },
        )
        output.append(case)
    if labels:
        raise ValueError(f"Unscored labels: {sorted(labels)}")
    return output, tally(output, methods)


def answer_questions(spec, templates):
    answers = []
    for question in spec["questions"]:
        available = [templates.get(candidate_key(key)) for key in question["keys"]]
        helpful = [entry for entry in available if entry is not None]
        codes = [entry["value"] for entry in helpful]
        verdict = "CLARIFY" if not helpful else "DIAGNOSE"
        follow_up = [
            spec["follow_up_by_predicate"][key[2]]
            for key in question["keys"]
            if key[2] in spec["follow_up_by_predicate"]
        ] if verdict == "CLARIFY" else []
        answers.append({
            **question,
            "verdict": verdict,
            "codes": codes,
            "evidence": helpful,
            "follow_up": follow_up,
            "correct": [verdict, codes, follow_up] == question["expected"],
        })
    return answers


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, encoding="utf-8").strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", required=True, type=Path)
    parser.add_argument("--labels", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()

    started_at = datetime.now(timezone.utc).astimezone()
    spec = json.loads(args.fixture.read_text(encoding="utf-8"))
    with args.labels.open(encoding="utf-8", newline="") as handle:
        label_rows = list(csv.DictReader(handle, delimiter="\t"))
    labels = {
        row["id"]: ({"pass": True, "fail": False}[row["expected"]], row["manual_rationale"])
        for row in label_rows
    }
    if len(labels) != len(label_rows):
        raise ValueError("Duplicate manually annotated claim")
    facts = read_facts(spec, read_sources(spec))
    templates = read_templates(spec, facts)
    claims, results = compare_claims(spec, labels, facts, templates)
    questions = answer_questions(spec, templates)

    args.out.mkdir(parents=True, exist_ok=False)
    shutil.copyfile(__file__, args.out / "source.py")
    write_json(args.out / "observations.json", facts)
    write_json(args.out / "claim_results.json", claims)
    write_json(args.out / "question_results.json", questions)
    summary = {
        "claims": results,
        "questions": {"correct": sum(row["correct"] for row in questions), "total": len(questions)},
    }
    write_json(args.out / "summary.json", summary)
    finished_at = datetime.now(timezone.utc).astimezone()
    write_json(args.out / "manifest.json", {
        "run_id": args.out.name,
        "status": "SUCCESS",
        "exit_code": 0,
        "mode": "offline hand-annotated mechanism benchmark",
        "started_at": started_at.isoformat(),
        "finished_at": finished_at.isoformat(),
        "git_commit": git("rev-parse", "HEAD"),
        "git_dirty": bool(git("status", "--porcelain")),
        "random_seed": None,
        "algorithm_version": spec["version"],
        "data_hash": spec["sources"],
        "config_hash": fingerprint(args.fixture),
        "label_hash": fingerprint(args.labels),
        "command": [sys.executable, *sys.orig_argv[1:]],
        "cwd": str(ROOT),
        "environment": {"python": platform.python_version(), "os": platform.platform()},
        "files": {path.name: fingerprint(path) for path in sorted(args.out.iterdir())},
    })
    print(f"Claims: {len(claims)}, template questions: {len(questions)}")
    for method, row in results.items():
        print(f"{method}: {row['counts']}")
    print(f"Template questions correct: {summary['questions']['correct']}/{len(questions)}")


if __name__ == "__main__":
    main()
