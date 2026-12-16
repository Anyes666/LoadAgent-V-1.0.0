"""LY-MODE-1.0 首日自主组车的静态金额必要条件。仅依赖冻结表的字段。

每票至多用一次。任意子集的净运费减最低计入人工之和不超过各票正部之和。
放开容量、时间、配载、资质和其余成本，允许空集时，上界可由正贡献票取到。
在这个放宽的纯金额问题里，支付正车费的保本条件是充要的。在实际业务中仅
是必要条件，且以旧 D2 人工按票归属、其他成本非负、无其他收入为前提。
同线合并还放开了点位限制。全网合计仅供对账，不代表任何一辆车的可用收入。
"""
import re


FOCUS = "L07-P01"
TIERS = ("strict", "ordinary", "nonIso")
TARGET_FEN = 300_000  # 负责人确认逐车目标。此处仅用可支付上界筛查，毛利扣项另核。


def _integer(value, minimum=None):
    if type(value) is not int or (minimum is not None and value < minimum):
        raise ValueError("invalid integer or unit")
    return value


def _unique(rows, key):
    if not isinstance(rows, list):
        raise ValueError("expected array")
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("expected record")
        value = row.get(key)
        if not isinstance(value, str) or not value.strip() or value in seen:
            raise ValueError(f"missing or duplicate {key}")
        seen.add(value)
        yield row


def _profile(p):
    stop = p.get("stop")
    if (not isinstance(stop, str) or not re.fullmatch(r"L[0-9]{2}-P[0-9]{2}", stop)
            or p.get("lane") != stop[:3]):
        raise ValueError("invalid anonymous point or lane")
    for k in ("hard", "solo", "auto", "requiresDeclaration"):
        if type(p.get(k)) is not bool:
            raise ValueError(f"missing or invalid {k}")
    if not isinstance(p.get("kind"), str) or not p["kind"].strip():
        raise ValueError("missing kind")
    # 旧 pack.construct 的分流不变量，避免漏标隔离或把专项当作普通。
    ordinary = p["solo"] and p["kind"] != "FORM"
    expected = "ISO" if p["hard"] else "STANDARD" if ordinary else "EXPERT"
    if p.get("channel") != expected or (p["auto"] and (expected != "STANDARD" or p["requiresDeclaration"])):
        raise ValueError("inconsistent channel or review")
    # linyi_calibration.flow.recipe 与 accounts.cost_model，3600 分/人时。
    labor = 45 + 45 * _integer(p.get("intakeN"), 1) + (0 if p["auto"] else 212)
    net = _integer(p.get("netFreightFen"))
    values = dict(count=1, weightG=_integer(p.get("weightG"), 1),
                  declaredMm3=_integer(p.get("declaredMm3"), 1),
                  netFreightFen=net, freightFen=_integer(p.get("freightFen")),
                  laborFen=labor, maxPayableFen=max(0, net - labor))
    # strict 同 linyi_modes.layout.eligible。ordinary 只去掉身份申报要求。
    if p["hard"]:
        return (), values
    if not ordinary:
        return ("nonIso",), values
    return (TIERS[1:] if p["requiresDeclaration"] else TIERS), values


def _fees(vehicles):
    if not isinstance(vehicles, dict):
        raise ValueError("missing vehicle catalog")
    fees = {}
    for t in _unique(vehicles.get("templates"), "code"):
        if t.get("source") not in ("CONTRACT", "HIRED", "SLOT"):
            raise ValueError("unknown vehicle source")
        if t["source"] != "CONTRACT":
            continue
        mm = t.get("mm")
        if not isinstance(mm, list) or len(mm) != 3:
            raise ValueError("missing vehicle dimensions")
        length = str(_integer(mm[0], 1))
        if length in fees:
            raise ValueError("duplicate contract length")
        fees[length] = _integer(t.get("cost_fen"), 1)
    if not fees:
        raise ValueError("no contract template")
    return fees


def _history(anchors, tiers):
    # 只取 grounds.clean 给出的名义资格。登记车费不能当成可购买的报价。
    fees = []
    for a in _unique(anchors, "ref"):
        if not isinstance(a.get("issues"), list):
            raise ValueError("missing anchor review")
        if a["issues"]:
            continue
        if not isinstance(a.get("stop"), str):
            raise ValueError("missing anchor point")
        if _integer(a.get("mm"), 1) == 13_000 and a["stop"] == FOCUS:
            fees.append(_integer(a.get("fee"), 1))
    verified = fees == [730_000, 730_000]
    comparison = {}
    if verified:
        for key, result in tiers.items():
            focus = result["points"].get(FOCUS)
            if focus is not None:
                comparison[key] = dict(
                    gapFen=fees[0] - focus["maxPayableFen"],
                    netGapFen=fees[0] - focus["netFreightFen"],
                    grossGapFen=fees[0] - focus["freightFen"],
                )
    return dict(matchedCount=len(fees), feeFen=fees[0] if verified else None,
                byTier=comparison, isQuote=False)


def _compare(fee, points, lanes):
    focus = points.get(FOCUS)
    result = dict(costFen=fee, focusGapFen=None if focus is None else fee - focus["maxPayableFen"])
    for name, groups in (("points", points), ("lanes", lanes)):
        margins = [v["maxPayableFen"] - fee for v in groups.values()]
        result[name + "AtBreakEven"] = sum(m >= 0 for m in margins)
        result[name + "Positive"] = sum(m > 0 for m in margins)
        result[name + "AtLegacyTarget"] = sum(m >= TARGET_FEN for m in margins)
    return result


def analyze(profiles, vehicles, anchors):
    """输入首日模板、完整车辆字典、历史登记数组。gapFen 正值表示缺口。"""
    items = [(p.get("stop"), p.get("lane"), *_profile(p)) for p in _unique(profiles, "id")]
    if not items:
        raise ValueError("no first-day profiles")
    points = sorted({row[0] for row in items})
    lanes = sorted({row[1] for row in items})
    fees = _fees(vehicles)
    tiers = {}

    def blank():
        return dict.fromkeys(items[0][3], 0)

    for tier in TIERS:
        total = blank()
        by_point = {k: blank() for k in points}
        by_lane = {k: blank() for k in lanes}
        for point, lane, groups, values in items:
            if tier in groups:
                for dest in (total, by_point[point], by_lane[lane]):
                    for k, value in values.items():
                        dest[k] += value
        contracts = {k: _compare(fee, by_point, by_lane) for k, fee in fees.items()}
        tiers[tier] = dict(total=total, points=by_point, lanes=by_lane, contracts=contracts)
    return dict(inputCount=len(items), pointCount=len(points), laneCount=len(lanes),
                focus=FOCUS, tiers=tiers, anchor13m=_history(anchors, tiers))
