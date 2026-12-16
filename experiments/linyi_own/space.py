"""LY-OWN 单点固定货列复核。预装按均匀块，本仓按 LY-CAL 件重分摊。"""

from experiments.linyi_calibration.moments import _offsets
from experiments.linyi_modes.fixed_space import END, GAP, inspect
from experiments.linyi_modes.layout import occupy


def _block(truck, preload, width, height):
    if any(type(v) is not int or v <= 0 for v in (width, height, preload["mm3"])):
        raise ValueError("invalid preload envelope")
    length, inner, _ = truck["mm"]
    area = width * height
    dx = (preload["mm3"] + area - 1) // area
    x = min(length - END - dx, (8 * length - 5 * dx) // 10)
    return dict(key="PRELOAD", owner="BASE", stop=1, xyz=[x, (inner - width) // 2, 0],
                mm=[dx, width, height], grams=preload["grams"], lift_mm=0, cg2=[dx, width])


def _stages(truck, units, offsets, errors):
    """装入和逆序退出共用原位前缀，预装即发车时只算一次。"""
    length, width, _ = truck["mm"]
    mass = mx = my = 0
    checks = []
    for n, (unit, (sx, sy)) in enumerate(zip(units, offsets, strict=True), 1):
        x, y, _ = unit["xyz"]
        a, b = unit["cg2"]
        g = unit["grams"]
        mass += g
        mx += g * (2 * x + a) + sx
        my += g * (2 * y + b) + sy
        stage = "PRELOAD" if unit["owner"] == "BASE" else (
            "DEPARTURE" if n == len(units) else "PREFIX")
        required = stage != "PREFIX"
        x_ok = 2 * length * mass <= 5 * mx <= 8 * length * mass
        y_ok = abs(my - width * mass) <= 400 * mass
        if required and not x_ok:
            errors.append(f"PIECE_CG_X[{stage}]")
        if required and not y_ok:
            errors.append(f"PIECE_CG_Y[{stage}]")
        checks.append(dict(stage=stage, count=n, massG=mass, moment2Gmm=[mx, my],
                           centered=x_ok and y_ok, required=required))
    return checks


def audit(truck, preload, lines, width=2200, height=2600):
    """按给定票序和具序复核。legs 为均匀假设，stageChecks 为件级假设。

    调用方负责同点与经营准入。无可核验配方或登记不符属于输入错误。
    """
    length, inner, _ = truck["mm"]
    units, offsets = [], []
    if preload is not None:
        units.append(_block(truck, preload, width, height))
        offsets.append((0, 0))
    load_s = depth = 0
    for i, p in lines:
        if p["kind"] == "FORM" or not p["units"]:
            raise ValueError("no verifiable piece recipe")
        offsets.extend(_offsets(p))  # 内含 pack.verify，每票只复核一次。
        _, _, span, seconds = occupy(p, 0)
        depth += span
        load_s += seconds
        for j, u in enumerate(p["units"]):
            a, b, h = u["mm"]
            units.append(dict(key=f"{i}.{j}", owner="LOCAL", stop=1, mm=[a, b, h],
                              grams=u["grossG"], lift_mm=u["liftMm"], cg2=[a, b]))

    # 无预装时 depth 多含一个间隙。整列近门端向下取整到毫米。
    if preload is None:
        span = depth - GAP if units else 0
        x = (length - span) // 2 + span + GAP
    else:
        x = units[0]["xyz"][0]
    for unit in units:
        if unit["owner"] == "LOCAL":
            a, b, _ = unit["mm"]
            x -= GAP + a
            unit["xyz"] = [x, (inner - b) // 2, 0]

    fixed = inspect(truck, units)
    errors = fixed["errors"].copy()
    checks = _stages(truck, units, offsets, errors)
    departure = fixed["legs"][1]
    return dict(ok=not errors, errors=errors, units=units, legs=fixed["legs"],
                massG=departure["mass_g"], cubeMm3=departure["volume_mm3"], loadS=load_s,
                stageChecks=checks, safetyCertified=False)
