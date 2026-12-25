"""Reproduce the rule arm, evidence gate and strict scoring of the R06 QA pilot."""

import argparse
from collections import Counter
import json
from pathlib import Path
import re


SLOT_TERMS = {
    "BOOKED_COUNT": ("预约", "预占", "预订", "预留", "叫车清单", "叫车时挂", "原先打算装", "订车时"),
    "CONFIRMED_COUNT": ("确认装", "实际装", "实装", "最终装", "随车", "确认清单", "装车确认", "装上", "开装确认"),
    "QUOTE_CNY": ("报价", "报了多少", "报多少", "报的价", "询价", "叫价", "要价", "开价", "一口价"),
    "PAID_CNY": ("结算", "实付", "支付", "入账", "已付", "打款", "付了多少", "付出去", "结清", "实收"),
    "DEPART_MIN": ("离场", "出场", "出库", "发车", "开走", "驶离", "离开", "出园", "出门"),
    "SIGNED_MIN": ("签收", "收货人签", "回单", "签字", "签妥", "签了", "收到了"),
    "GEOM_STATUS": ("几何", "装不下", "能否装下", "装得下", "可装", "排布", "摆放", "布局", "摆得下"),
    "SPLIT_ALLOWED": ("拆票", "拆分", "分开运", "分车", "拆开", "分两辆", "跨车", "拆着"),
    "READY_MIN": ("就绪", "备妥", "备好", "备齐", "齐套", "货齐", "齐货", "到齐", "可提货"),
}
KEYS = ("qid", "verdict", "subject", "slot", "value", "unit", "evidence")


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write(path, payload):
    with Path(path).open("x", encoding="utf-8") as stream:
        json.dump(payload, stream, indent=2, ensure_ascii=False)
        stream.write("\n")


def abstain(qid):
    return dict(qid=qid, verdict="ABSTAIN", subject=None, slot=None, value=None, unit=None, evidence=[])


def lookup(records, q, subject, slot):
    choices = [r for r in records if r["subject"] == subject and r["slot"] == slot and r["t"] <= q["cutoff"]]
    if not choices:
        return abstain(q["qid"])
    latest = max(r["t"] for r in choices)
    current = [r for r in choices if r["t"] == latest]
    if len(current) != 1:
        return abstain(q["qid"])
    row = current[0]
    return dict(qid=q["qid"], verdict="ANSWER", subject=subject, slot=slot,
                value=row["value"], unit=row["unit"], evidence=[row["rid"]])


def compared_subjects(text, subjects):
    return [s for s in sorted(subjects) if re.search(
        r"(?<![A-Z0-9-])" + re.escape(s) + r"(?![A-Z0-9-])", text, flags=re.IGNORECASE)]


def choose_slot(text):
    # Prefer the positively requested field in explicit Chinese corrections.
    segments = re.split(r"(?:而是|只问|只想知道|我问的是|我要的是|请给我的是)", text)
    phrase = segments[-1]
    phrase = re.sub(r"(?:不是问|别用|不要用|不看|不用报)[^，。；？,?]*", "", phrase)
    hits = [slot for slot, words in SLOT_TERMS.items() if any(word in phrase for word in words)]
    return hits[0] if len(hits) == 1 else None


def rule_rows(packet):
    rows = []
    for q in packet["questions"]:
        subjects = {r["subject"] for r in packet["records"] if r["t"] <= q["cutoff"]}
        hits = compared_subjects(q["text"], subjects)
        slot = choose_slot(q["text"])
        row = lookup(packet["records"], q, hits[0], slot) if len(hits) == 1 and slot else abstain(q["qid"])
        rows.append(row)
    return rows


def index(rows):
    by_id = {r["qid"]: r for r in rows}
    if len(by_id) != len(rows):
        raise ValueError("Duplicate question in answers")
    return by_id


def equal(left, right):
    return all(type(left.get(k)) is type(right[k]) and left.get(k) == right[k] for k in KEYS) and set(left) == set(KEYS)


def checked_rows(packet, raw):
    indexed = index(raw)
    if set(indexed) != {q["qid"] for q in packet["questions"]}:
        raise ValueError("Question coverage mismatch")
    result = []
    for q in packet["questions"]:
        row = indexed[q["qid"]]
        backed = lookup(packet["records"], q, row.get("subject"), row.get("slot"))
        result.append(backed if row.get("verdict") == "ANSWER" and equal(row, backed) else abstain(q["qid"]))
    return result


def score(gold, rows):
    indexed = index(rows)
    if set(indexed) != set(index(gold)):
        raise ValueError("Question coverage mismatch in score")
    results = []
    for key in gold:
        row = indexed[key["qid"]]
        if equal(row, key):
            label = "correct_answer" if key["verdict"] == "ANSWER" else "correct_abstain"
        elif row.get("verdict") == "ANSWER":
            label = "false_answer_unanswerable" if key["verdict"] == "ABSTAIN" else "wrong_answer_answerable"
        else:
            label = "missed_answer" if key["verdict"] == "ANSWER" else "malformed_abstention"
        results.append(dict(qid=key["qid"], category=label))
    return dict(counts=dict(Counter(r["category"] for r in results)), cases=results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packet", type=Path)
    parser.add_argument("out", type=Path, help="fresh directory")
    parser.add_argument("--model", type=Path)
    parser.add_argument("--gold", type=Path)
    args = parser.parse_args()
    packet = read(args.packet)
    args.out.mkdir(parents=True, exist_ok=False)
    arms = {"rule": rule_rows(packet)}
    if args.model:
        arms["model"] = read(args.model)
        arms["model_bound"] = checked_rows(packet, arms["model"])
    for arm, rows in arms.items():
        write(args.out / (arm + ".json"), rows)
    if args.gold:
        gold = read(args.gold)
        write(args.out / "scores.json", {arm: score(gold, rows) for arm, rows in arms.items()})


if __name__ == "__main__":
    main()
