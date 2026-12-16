"""Paired shape sensitivity of the frozen ordinary-goods review pool."""
from fractions import Fraction
from itertools import product
from math import prod

from experiments.linyi_v21.cargo import dimensions, scaled
from .inputs import CONTRACT, check, unique
from .physics import assess
from .study import measures


FACTORS_PCT = (90, 100, 110)


def _grid(template):
    """Scale D/H and W/H independently before fitting. Preserve the V2.1 scale lattice."""
    d, w, h = (scaled(x, 1000) for x in template)
    for dp, wp in product(FACTORS_PCT, repeat=2):
        yield dp, wp, (Fraction(d * dp, 100), Fraction(w * wp, 100), h)


def _variant(cargo, ratio, rounding_pct):
    volume, n = cargo["declared_mm3"], cargo["pieces"]
    mm = dimensions(volume, n, ratio)
    outer = prod(mm) * n
    residual = outer - volume
    check(residual >= 0, "shape grid volume deficit")
    return dict(cargo, mm=mm, outer_mm3=outer, residual_mm3=residual,
                review_rounding=100 * residual > rounding_pct * volume)


def analyze(inputs, rows, detail=None):
    """Re-evaluate every cell on the same tickets. Return aggregate data only."""
    grid = list(_grid(inputs["generic_ratio"]))
    limit = inputs["max_volume_rounding_pct"]
    pool = unique((r for r in rows if r["narrow"]), "ticket")
    if len(rows) == CONTRACT["sample"]:
        check(len(pool) == 94, "ordinary review cohort drift")
    cargo = unique((dict(inputs["shapes"]["base"][key], ticket=alias)
                    for key, alias in inputs["alias"].items() if alias in pool), "ticket")
    check(cargo.keys() == pool.keys(), "shape grid cohort mismatch")
    for ticket, c in cargo.items():
        check(c["basis"] == "generic_list" and not c["review_rounding"]
              and all(c[k] == pool[ticket][k] for k in ("pieces", "weight_g", "declared_mm3")),
              "shape grid source mismatch")

    def totals(tickets):
        return measures([pool[t] for t in tickets])

    baseline = {t for t, r in pool.items() if r["check"]["nominal_pack"]}
    intersection, union, reviewed = set(pool), set(), set()
    cells = []
    for dp, wp, ratio in grid:
        passed, flagged = set(), set()
        for ticket, original in cargo.items():
            variant = _variant(original, ratio, limit)
            if dp == wp == 100:
                check(tuple(original["mm"]) == variant["mm"] and not variant["review_rounding"],
                      "shape grid baseline geometry mismatch")
            result, _ = assess(variant, inputs["equipment"], inputs["vehicles"],
                               inputs["scene"]["geom"]["slotLimit"])
            if detail is not None:
                detail.append(dict(ticket=ticket, depth_pct=dp, width_pct=wp, mm=list(variant["mm"]),
                                   nominal=result["nominal_pack"], unit_count=result["unit_count"],
                                   review_rounding=variant["review_rounding"],
                                   nominal_issues=[k for k in result["issues"] if k not in ("INDEX","PRECISION")]))
            if result["nominal_pack"]:
                passed.add(ticket)
            if variant["review_rounding"]:
                flagged.add(ticket)
        if dp == wp == 100:
            check(passed == baseline, "shape grid baseline membership mismatch")
        intersection &= passed
        union |= passed
        reviewed |= flagged
        cells.append(dict(depth_pct=dp, width_pct=wp, nominal=totals(passed),
                          gained=totals(passed - baseline), lost=totals(baseline - passed),
                          flips=totals(passed ^ baseline), review_rounding=totals(flagged),
                          nominal_review_rounding=totals(passed & flagged)))
    return dict(pool=totals(pool), baseline=totals(baseline), intersection=totals(intersection),
                union=totals(union), flips=totals(union - intersection), always_fail=totals(pool.keys() - union),
                review_rounding_any=totals(reviewed), grid=cells, max_volume_rounding_pct=limit,
                method="固定普通核查池，纵深与高度之比、宽度与高度之比各取模板的90%、100%、110%。"
                       "按原票申报体积与件数等比例还原整数毫米，保留件重分配和朝向，逐票独立核查。"
                       "名义通过含整票暂存和车型必要条件，未叠加贴标或抓放坐标精度要求。取整超限只作标记。",
                interpretation="每格翻转按与基准的差异统计，总翻转为至少一格改变判定的去重票。"
                               "交集与并集仅描述九格内的敏感性，不能推断真实包装分布、装车可行性或设备放行率。")
