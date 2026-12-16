"""Equivalent cuboids for sensitivity tests. A piece is not a measured package."""
import re
from datetime import datetime, timedelta
from decimal import Decimal
from functools import lru_cache
from math import prod

from .inputs import check

# Only anchored product forms. No inference of contents, stack strength or actual dimensions.
FORMS = (
    (r"(智能|普通|陶瓷|分体|连体)?(马桶|坐便器)", "TOILET_EQUIVALENT"),
    (r"(手|平板|小|折叠|搬运)?推车", "TROLLEY_PACKAGED_EQUIVALENT"),
    (r"(塑料|编织|纸|包装|吨|集装|手提|方便|垃圾)?袋子?", "BAG_EQUIVALENT"),
    (r"(汽车|摩托车|电动车|摩托|农用)?(轮胎|内胎|外胎)", "TIRE_EQUIVALENT"),
    (r"(塑料|铁|油|水|胶|涂料)?桶子?", "DRUM_EQUIVALENT"),
    (r"(木|墙|门|石膏|保温|泡沫|塑料|铝|钢|铁)?板材?|地板|搁板|玻璃板|门板|面板", "FLAT_PANEL_EQUIVALENT"),
    (r"管子|管材|铝材|门条|型材|线条|木条|钢管|铁管|塑料管|不锈钢管|窗帘杆|杆子|槽钢|角钢",
     "ELONGATED_EQUIVALENT"),
)


def classify(name, rules):
    if name not in rules["ambiguous_exact_names"]:
        for pattern, family in FORMS:
            if re.fullmatch(pattern, name):
                return family, "name_form"
        if name in rules["generic_exact_names"]:
            return "RECTANGULAR_PACKAGED_GOODS", "generic_list"
    return None, "unresolved"


def scaled(raw, scale):
    x = Decimal(str(raw)) * scale
    check(x.is_finite() and x == x.to_integral_value(), "unit precision")
    return int(x)


@lru_cache(maxsize=8192)
def dimensions(total, n, ratio):
    """Smallest common scale on a fixed lattice with integer edges covering declared volume."""
    check(total > 0 and n > 0 and len(ratio) == 3 and min(ratio) > 0, "invalid envelope")
    def edges(scale):
        return tuple(max(1, (r * scale + 500000) // 1000000) for r in ratio)
    low, high = 0, 1
    while prod(edges(high)) * n < total:
        high *= 2
    while high > low + 1:
        mid = (high + low) // 2
        if prod(edges(mid)) * n < total:
            low = mid
        else:
            high = mid
    return edges(high)


def reconstruct(order, rules, cfg, profile):
    n = order["pieces"]
    weight = scaled(order["weight_raw"], 1000)
    volume = scaled(order["volume_raw"], 10**9)
    check(type(n) is int and 0 < n <= weight and volume > 0, "invalid source quantity")
    family, basis = classify(order["name_for_rules"], rules)
    # Alternatives depend only on the unresolved name, never on truck capacity or solver outcome.
    template = family or cfg["profiles"][profile]
    spec = rules["templates"][template]
    ratio = tuple(scaled(r, 1000) for r in spec["ratio"])
    edges = dimensions(volume, n, ratio)
    residual = n * prod(edges) - volume
    grams, extra = divmod(weight, n)
    parts = [{"count": count, "grams": mass} for count, mass in [(extra, grams+1), (n-extra, grams)] if count]
    check(sum(g["count"] * g["grams"] for g in parts) == weight, "mass conservation")
    scan = datetime.fromisoformat(order["scan_proxy"])
    return dict(id=order["id"], year=order["year"], lane=order["lane_id"], stop=order["candidate_stop_id"],
                scan_proxy=scan.isoformat(), deadline_proxy=(scan + timedelta(hours=48)).isoformat(),
                clock_source=order["clock_source"], ready_assumption="whole_at_scan_proxy",
                pieces=n, weight_g=weight, declared_mm3=volume, outer_mm3=volume+residual,
                residual_mm3=residual, review_rounding=100*residual > cfg["max_volume_rounding_pct"]*volume,
                basis=basis, template=template, shape_reference=spec["reference"], profile=profile,
                mm=edges, mass_groups=parts, measured=False, top_load_g=None, allow_stack=False,
                allow_rotate=False, physical_execution_allowed=False)
