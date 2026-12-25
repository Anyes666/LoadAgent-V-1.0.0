"""Satisfaction only. No objective, loading order, previous plan, case or clock input."""
from ortools.sat.python import cp_model


def decide(shapes, length, width, deterministic_limit, seed):
    """Full rotatable integer rectangle model. Only an exhaustive negative is a proof."""
    if not deterministic_limit:
        return "UNKNOWN", None, {"status": "DISABLED"}
    model = cp_model.CpModel()
    xs, ys, coords, previous = [], [], [], {}
    for i, shape in enumerate(shapes):
        a, b = sorted(shape)
        x = model.NewIntVar(0, length, f"x{i}")
        y = model.NewIntVar(0, width, f"y{i}")
        turn = model.NewBoolVar(f"turn{i}")
        if a == b:
            model.Add(turn == 0)
        dx = a + (b-a)*turn
        dy = b - (b-a)*turn
        far = model.NewIntVar(0, length, f"far{i}")
        side = model.NewIntVar(0, width, f"side{i}")
        xs.append(model.NewIntervalVar(x, dx, far, f"ix{i}"))
        ys.append(model.NewIntervalVar(y, dy, side, f"iy{i}"))
        # Equal footprints can trade positions. This is a single lexicographic
        # key, NOT separate ordering restrictions on the two coordinates.
        rank = (width+1)*x + y
        if (a, b) in previous:
            model.Add(previous[a, b] < rank)
        previous[a, b] = rank
        coords.append((x, y, dx, dy))
    model.AddNoOverlap2D(xs, ys)
    model.AddCumulative(xs, [v[3] for v in coords], width)
    model.AddCumulative(ys, [v[2] for v in coords], length)
    error = model.Validate()
    if error:
        raise ValueError("invalid rectangular model: " + error)
    engine = cp_model.CpSolver()
    engine.parameters.random_seed = seed
    engine.parameters.num_search_workers = 1
    engine.parameters.max_deterministic_time = deterministic_limit
    code = engine.Solve(model)
    detail = dict(status=engine.StatusName(code), branches=engine.NumBranches(),
                  conflicts=engine.NumConflicts(), deterministic=engine.ResponseProto().deterministic_time)
    if code in (cp_model.FEASIBLE, cp_model.OPTIMAL):
        return "PLACED", [tuple(engine.Value(v) for v in row) for row in coords], detail
    if code == cp_model.INFEASIBLE:
        return "INFEASIBLE", None, detail
    if code == cp_model.UNKNOWN:
        return "UNKNOWN", None, detail
    raise RuntimeError("solver failure: " + detail["status"])
