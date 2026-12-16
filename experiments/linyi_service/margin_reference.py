"""After-the-fact reference check. Read the same 95 batch records. No new DES runs."""
from collections import Counter
from decimal import Decimal
from statistics import median
import sys

from .archive import Run, OPS, WH, ROOT, DESIGN, read, check, dump, attest
from . import history, historical_check

GOAL = DESIGN["pricing"]["goalFen"]
MONEY = ("总运费", "运费", "车费合计", "单车毛利")
WINDOWS = ("all", "prior", "later", "undated")
SUBSETS = ("priced", "unique", "uniqueMatched")
LABELS = dict(all="全窗", prior="截点前", later="截点起", undated="发车时间缺失",
              priced="有价", unique="有价且单批任务", uniqueMatched="再限同点")


def confusion(pairs):
    """Pairs of original and replacement pass flags, both known."""
    check(all(type(a) is type(b) is bool for a, b in pairs), "incomplete threshold pair")
    count = Counter(pairs)
    positive, negative = count[True, True], count[False, False]
    lose, gain = count[True, False], count[False, True]
    check(positive + negative + lose + gain == len(pairs), "confusion coverage")
    return dict(n=len(pairs), original=positive + lose, replaced=positive + gain,
                both=positive, neither=negative, lost=lose, gained=gain, flipped=lose + gain)


def _median(values):
    # No individual or pair medians. Keep half cents instead of rounding in the check.
    if len(values) < 3:
        return None
    mid = median([Decimal(v) for v in values])
    return int(mid) if mid == int(mid) else float(mid)


def _flags(r, tasks, stops, flat, vehicle):
    at = r["departed"]
    window = "undated" if at is None else "prior" if history._prior(r) else "later"
    q = r["车费合计"]
    one = not history._blank(r["task"]) and tasks[r["task"]] == 1
    comparable = q is not None
    within = (r["m3"] * 10**9 <= vehicle["limit_mm3"] and r["kg"] * 1000 <= vehicle["payload_g"])
    check(r["kg"] > 0 and r["m3"] > 0, "unknown batch scale")
    row = dict(window=window, priced=comparable, unique=one, matched=r["stop"] in stops, size=within,
               recordedSameLength=r["length"] == "17.5", publishedTripMargin=None, grossDifference=None,
               freightDifference=None, atFlat=None, differenceFen=None, triple=None)
    if not comparable:
        return row
    check(all(type(r[k]) is int for k in MONEY) and q >= 0, "incomplete batch amounts")
    gross, proxy, declared = r["总运费"] - q, r["运费"] - q, r["单车毛利"]
    flags = [i >= GOAL for i in (gross, proxy, declared)]
    check((gross, proxy, declared) == tuple(historical_check._margins(r).values()), "batch margin drift")
    row.update(grossDifference=flags[0], freightDifference=flags[1], publishedTripMargin=flags[2],
               atFlat=r["运费"] - flat >= GOAL, differenceFen=proxy - declared, triple=all(flags))
    return row


def _group(pairs, flat):
    rows = [r for r, _ in pairs]
    flags = [f for _, f in pairs]
    check(all(r["priced"] for r in flags), "group includes missing price")
    def compare(known, alternative):
        return confusion([(f[known], f[alternative]) for f in flags])
    def scale(items):
        return dict(n=len(items), typical={k: _median([r[k] for r in items]) for k in (*history.LOAD, *MONEY)})
    plausible = [r for r, f in pairs if f["triple"] and f["size"]]
    fees = [r["车费合计"] for r in rows]
    gaps = [f["differenceFen"] for f in flags]
    return dict(n=len(rows), triple=sum(f["triple"] for f in flags), size=sum(f["size"] for f in flags),
                scalePass=scale(plausible), notTriple=scale([r for r, f in pairs if not f["triple"]]),
                documentedSameLength=sum(f["recordedSameLength"] for f in flags),
                tripleWithinSameLength=sum(f["recordedSameLength"] and f["triple"] and f["size"] for f in flags),
                priceMedianFen=_median(fees), medianAbsoluteErrorFen=_median([abs(c - flat) for c in fees]),
                actualFeeVsFixed=compare("freightDifference", "atFlat"),
                reportedVsActualFee=compare("publishedTripMargin", "freightDifference"),
                reportedVsFixed=compare("publishedTripMargin", "atFlat"),
                residual=dict(n=len(gaps), negative=sum(v < 0 for v in gaps), equal=gaps.count(0),
                              positive=sum(v > 0 for v in gaps), medianFen=_median(gaps)))


def inspect(cars, stops, flat, vehicle):
    check(type(flat) is int and flat >= 0 and vehicle["mm"][0] == 17500, "fixed reference")
    check(cars and len({r["batch"] for r in cars}) == len(cars), "duplicate batch")
    tasks = Counter(r["task"] for r in cars if not history._blank(r["task"]))
    pairs = [(r, _flags(r, tasks, stops, flat, vehicle)) for r in cars]
    result = {}
    for w in WINDOWS:
        pool = [(r, a) for r, a in pairs if w == "all" or a["window"] == w]
        priced = [(r, a) for r, a in pool if a["priced"]]
        unique = [(r, a) for r, a in priced if a["unique"]]
        same = [(r, a) for r, a in unique if a["matched"]]
        result[w] = dict(n=len(pool), unpriced=len(pool)-len(priced), priced=_group(priced, flat),
                         unique=_group(unique, flat), uniqueMatched=_group(same, flat))
    for k in ("n", "unpriced"):
        check(result["all"][k] == sum(result[w][k] for w in WINDOWS[1:]), "missing time group")
    for s in SUBSETS:
        for k in ("n", "triple", "size"):
            check(result["all"][s][k] == sum(result[w][s][k] for w in WINDOWS[1:]), "scope mismatch")
    return result, {r["batch"]: a for r, a in pairs}


def main(e):
    files = ["history.py", "historical_check.py", "margin_reference.py", OPS/"income.py",
             WH/"money.py", WH/"road.py", ROOT/"tests/test_linyi_service_reference.py"]
    with Run("reference", "margin_reference " + e, files, dict(scope="post-hoc, same source batches only")) as t:
        ep, _, em = t.source(e, "evidence", ["scales.json", "certificate.json"])
        original = read(ep/"scales.json")["history"]
        ip, iv, im = t.source(em["inputs_run"], "inputs", ["historical.json", "inputs.json"])
        t.m.update(evidence=e, input_run=im["run_id"], review=em["review"], evidenceHash=attest(e)["sha256"])
        t.note("check the same 95 enterprise batches against the frozen cutoff and scale")
        payload = read(iv/"inputs.json")
        cohort = payload["legacy"]["variants"]["return"]
        stops = {r["stop"] for r in cohort if r["stop"] is not None}
        inventory, hashes, _, points = history._identity(t.pin, cohort)
        cars = history._cars(t.pin, inventory, hashes, points)
        check(all(t.m["data_hash"]["inc_"+k] == im["data_hash"]["inc_"+k] for k in ("F09","F10")),
              "different workbook")
        flat = read(ep/"certificate.json")["midFen"]
        q = [r["车费合计"] for r in cars if r["车费合计"] is not None and history._prior(r)]
        check(flat == median(q) == read(ip/"historical.json")["vehicles"]["prior"]["fee_fen"]["median"],
              "new reference would alter the question")
        t.note("fixed amount versus each recorded fee and the separately reported margin")
        windows, detail = inspect(cars, stops, flat, payload["vehicle"])
        check((len(stops), len(cars), len(q)) == (24, 95, 27), "scope")
        for s, k in zip(SUBSETS, ("prior_priced", "prior_priced_unique_task", "matched_prior_priced_unique_task"),
                        strict=True):
            test, truth = windows["prior"][s], original[k]
            check((test["n"], test["triple"]) == (truth["n"], truth["three_pass"]), "scale reference drift")
        public = dict(cutoff=history.PRIOR_CUTOFF.isoformat(), priceFen=flat, targetFen=GOAL, windows=windows,
                      dimensions=dict(payloadG=payload["vehicle"]["payload_g"], volumeMm3=payload["vehicle"]["limit_mm3"]),
                      scope="同一历史表账后复查。按批非按车，截点按发车时刻。三项分别为总运费减车费、运费减车费、登记单车毛利。"
                            "同点只对照到达部门，单批任务要求任务号非空且在完整两表只出现一次，不保证线上当时可知。"
                            "重方只比较登记值与模拟车两个总量上限，不推定历史装载方式或实际车辆。",
                      price="固定金额仅在运费减车费中替换车费。每批其余字段不变，不修改登记毛利。"
                            "按批有价和时间组分别统计，排除缺失时刻或费用时另行计数。未标注时点的差额不归作特定扣项。",
                      externalValidation=False, actualTripLinks=0, dispatch=False, changedOperations=False)
        dump(t.out/"reference.json", public)
        dump(t.private/"batch_flags.json", detail, True)
        t.note("historical reference only, no new vehicle or shipment credited")


if __name__ == "__main__":
    main(*sys.argv[1:])
