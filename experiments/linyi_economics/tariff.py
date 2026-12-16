"""Compare registered purchase prices with archived whole-vehicle tariffs."""

from fractions import Fraction
from itertools import product
from math import floor


LENGTHS = (4200, 6800, 9600, 13000, 17500)
CLOCKS = ("EXT", "LOCAL")
SIDES = ("FREE", "ONE", "TRIPLE120")
TARGET_FEN = 300_000
GRAMS_PER_TONNE = 1_000_000
MM3_PER_BILLING_TONNE = 3_200_000_000


def _integer(value, label, minimum=None):
    if type(value) is not int or (minimum is not None and value < minimum):
        raise ValueError(f"invalid integer for {label}")
    return value


def _pair(value):
    return [value.numerator, value.denominator]


def _components(grams, mm3):
    return Fraction(grams, GRAMS_PER_TONNE), Fraction(mm3, MM3_PER_BILLING_TONNE)


def _fleet(vehicles):
    trucks = {}
    for row in vehicles["templates"]:
        if row["source"] != "CONTRACT":
            continue
        length, width, height = [_integer(value, "contract dimension", 1) for value in row["mm"]]
        if length in trucks:
            raise ValueError("duplicate contract length")
        trucks[length] = (
            length * width,
            _integer(row["payload_g"], "contract payload", 1),
            min(_integer(row["limit_mm3"], "contract volume", 1), length * width * height),
            _integer(row["cost_fen"], "contract tariff", 1),
        )
    if set(trucks) != set(LENGTHS):
        raise ValueError("expected five registered contract lengths")
    return trucks


def _floor_terms(ps, templates, rate):
    catalog = []
    for profile, template in zip(ps, templates, strict=True):
        if type(template["eligible"]) is not bool:
            raise ValueError("invalid template eligibility")
        if not template["eligible"]:
            continue
        if template["stop"] != profile["stop"] or template["net"] != profile["netFreightFen"]:
            raise ValueError("profile and model template mismatch")
        grams = _integer(profile["weightG"], "registered weight", 1)
        mm3 = _integer(profile["declaredMm3"], "registered volume", 1)
        area = 0
        for unit in profile["units"]:
            length, width, _ = [_integer(value, "unit dimension", 1) for value in unit["mm"]]
            area += length * width
        if area != _integer(profile["area"], "template area", 1):
            raise ValueError("footprint mismatch")
        quantity = max(_components(grams, mm3))
        catalog.append((area, quantity, floor(quantity * rate + Fraction(1, 2))))
    if len(catalog) != 197:
        raise ValueError("expected 197 strict templates")
    return catalog


def _area_relaxation(terms):
    # Terms are (template footprint, template value). At most floor(A/a) of
    # the densest template fit. Every remaining unit of area earns at most
    # the next-best density, so the relaxed bound increases with that count.
    best_density = max(Fraction(value, area) for area, value in terms)
    best = {(area, value) for area, value in terms if Fraction(value, area) == best_density}
    if len(best) != 1:
        return None, None, best_density, best_density
    best_area, best_value = next(iter(best))
    second_density = max(
        (Fraction(value, area) for area, value in terms if (area, value) not in best),
        default=Fraction(0),
    )
    return best_area, best_value, best_density, second_density


def _area_upper(area, terms):
    best_area, best_value, best_density, second_density = terms
    if best_area is None:
        return area * best_density
    count, remainder = divmod(area, best_area)
    return count * best_value + remainder * second_density


def _area_summary(terms):
    area, value, best_density, second_density = terms
    return dict(bestAreaMm2=area, bestValue=None if value is None else _pair(value),
                highestDensityPerMm2=_pair(best_density), remainderDensityPerMm2=_pair(second_density),
                mode="densityOnly" if area is None else "integerBestCount")


def _tariff_row(length, truck, rate, by_quantity, by_price):
    area, grams, mm3, fee = truck
    weight, cube = _components(grams, mm3)
    threshold = fee / rate
    floor_price = floor(_area_upper(area, by_price))
    return dict(
        lengthMm=length, feeFen=fee, payloadG=grams, volumeMm3=mm3, floorAreaMm2=area,
        equalTariffQ=_pair(threshold),
        equalTariffPureMassG=_pair(threshold * GRAMS_PER_TONNE),
        equalTariffPureVolumeMm3=_pair(threshold * MM3_PER_BILLING_TONNE),
        fullPureMassQ=_pair(weight), fullPureVolumeQ=_pair(cube), theoreticalMixedQUpper=_pair(weight + cube),
        pureMassBreakEvenRateFenPerTonne=_pair(Fraction(fee, 1) / weight),
        pureVolumeBreakEvenRateFenPerM3=_pair(Fraction(fee * 1_000_000_000, mm3)),
        singleLayerQUpper=_pair(_area_upper(area, by_quantity)),
        singleLayerPurchaseUpperFen=floor_price, singleLayerPurchaseGapToFeeFen=fee - floor_price,
    )


def _history_purchase(grams, mm3, count, rate):
    weight, cube = _components(grams, mm3)
    low, high = max(weight, cube), weight + cube
    # Each half-up rounding error lies in (-1/2, +1/2]. Payment is integer.
    error = Fraction(count, 2)
    low_fen = max(0, floor(low * rate - error) + 1)
    high_fen = floor(high * rate + error)
    return low, high, low_fen, high_fen


def _history(anchors, trucks, rate):
    if len(anchors) != 14 or len({row["ref"] for row in anchors}) != 14:
        raise ValueError("expected 14 distinct historical tasks")
    history = []
    for row in anchors:
        if ((row["contract"] is not None and type(row["contract"]) is not bool)
                or (row["stop"] is not None and type(row["stop"]) is not str)):
            raise ValueError("invalid historical scope")
        if not (row["contract"] is True and row["stop"]):
            continue
        length = _integer(row["mm"], "historical truck length", 1)
        grams = _integer(row["grams"], "historical weight", 1)
        mm3 = _integer(row["mm3"], "historical volume", 1)
        count = _integer(row["tickets"], "historical ticket count", 1)
        low, high, low_fen, high_fen = _history_purchase(grams, mm3, count, rate)
        original = _integer(row["fee"], "historical vehicle fee", 1)
        fees = dict(originalHistory=original,
                    sameLengthScenario=trucks[length][3] if length in trucks else None,
                    simulated17500=trucks[17500][3])
        history.append(dict(
            originalLengthMm=length, tickets=count, weightG=grams, volumeMm3=mm3,
            billingQRange=[_pair(low), _pair(high)], purchaseFenRange=[low_fen, high_fen],
            roundingErrorBoundFen=_pair(Fraction(count, 2)), feesFen=fees,
            equalTariffQ={key: None if fee is None else _pair(fee / rate) for key, fee in fees.items()},
            purchaseMinusFeeFenRange={
                key: None if fee is None else [low_fen - fee, high_fen - fee]
                for key, fee in fees.items()
            },
        ))
    if len(history) != 6:
        raise ValueError("expected six directional contract tasks")
    return sorted(history, key=lambda row: (row["originalLengthMm"], row["weightG"], row["volumeMm3"]))


def _minimum_cut(after, before, threshold):
    if after >= threshold:
        return [0, 1]
    if before < threshold:
        return None
    return _pair(Fraction(threshold - after, before - after))


def _burden(ceilings, trucks):
    by_key = {}
    for row in ceilings["results"]:
        if row["scope"] != "ALL" or row["side"] not in SIDES:
            continue
        length = _integer(row["length"], "prior vehicle length", 1)
        key = (row["clock"], length, row["side"])
        if key in by_key:
            raise ValueError("duplicate prior ceiling")
        by_key[key] = row
    keys = list(product(CLOCKS, LENGTHS, SIDES))
    if set(by_key) != set(keys):
        raise ValueError("incomplete prior ceiling scope")
    burden = []
    for (clock, length, side) in keys:
        row = by_key[clock, length, side]
        fee = _integer(row["fee"], "prior vehicle fee", 1)
        before = _integer(row["maxA"], "prior revenue ceiling")
        after = _integer(row["maxDirect"], "prior post-work ceiling")
        if fee != trucks[length][3] or after > before:
            raise ValueError("prior ceiling disagrees with tariff or work ordering")
        burden.append(dict(clock=clock, scope="ALL", side=side, lengthMm=length, feeFen=fee,
                           maxAFen=before, maxDirectFen=after,
                           breakEvenCut=_minimum_cut(after, before, fee),
                           targetCut=_minimum_cut(after, before, fee + TARGET_FEN)))
    return burden


def analyze(ps, model, vehicles, anchors, rate, ceilings):
    """Return JSON-ready arithmetic from the pinned LY-VIA-1.0 inputs."""
    num, den = [_integer(value, "purchase rate", 1) for value in rate]
    price = Fraction(num, den)
    trucks = _fleet(vehicles)
    catalog = _floor_terms(ps, model["templates"], price)
    by_quantity = _area_relaxation([(area, q) for area, q, _ in catalog])
    by_price = _area_relaxation([(area, fen) for area, _, fen in catalog])
    return dict(
        fleet=[_tariff_row(length, trucks[length], price, by_quantity, by_price) for length in LENGTHS],
        history=_history(anchors, trucks, price),
        burden=_burden(ceilings, trucks),
        rateFenPerBillingTonne=_pair(price),
        densitySwitchKgPerM3=_pair(Fraction(625, 2)),
        targetMarginFen=TARGET_FEN,
        singleLayer=dict(templates=len(catalog), byBillingQ=_area_summary(by_quantity),
                         byPurchaseFen=_area_summary(by_price)),
        basis=dict(
            fractions="Exact [numerator, denominator]. Cut fractions run from 0 to 1.",
            fare="Tariff-only equality against purchase-of-space, before per-ticket rounding and other charges.",
            pureMixed="Pure mass/volume use truck caps. Mixed adds both as a relaxed upper bound.",
            singleLayer="Unlimited template repetitions, registered billing dimensions, fixture-inclusive floor area. Area-only upper bound without arrangement, payload or fit certification.",
            history="Historical task aggregate weight and volume bound sum of per-ticket billing quantities. Rounding is half-up per ticket. Both catalogue prices are scenarios without fit certification.",
            burden="Uniform reduction of B* work charges. Convex combination of separate archived maxima is a necessary upper bound. Null means even full reduction cannot reach the threshold.",
        ),
    )
