"""Isolated fixed-manifest check under the public two-layer research rules."""
from dataclasses import dataclass
from math import isfinite

from experiments.linyi_public_fifo.fifo import columns, try_load
from experiments.linyi_public_fifo.inputs import Case, require
from experiments.linyi_public_fifo.verify import check_layout

from .exact import decide
from .skyline import witness


@dataclass(frozen=True)
class Budget:
    max_nodes: int = 297_216
    deterministic_limit: float = 2.0
    seed: int = 0

    def __post_init__(self):
        require(type(self.max_nodes) is int and self.max_nodes >= 0, "invalid node budget")
        require(type(self.deterministic_limit) in (float, int) and isfinite(self.deterministic_limit)
                and self.deterministic_limit >= 0, "invalid solver budget")
        require(type(self.seed) is int and 0 <= self.seed <= 2**31-1, "invalid seed")


@dataclass(frozen=True)
class Result:
    verdict: str
    reason: str
    method: str
    stats: dict
    layout: list | None
    nodes: int
    solver: dict
    stages: dict

    def contract(self):
        """Only a verified PLACED can release a vehicle. Preserve diagnostic codes."""
        if self.verdict == "PLACED":
            require(self.reason == 'PLACED' and bool(self.layout), 'missing positions')
            return "PLACED", self.stats, self.layout
        require(self.layout is None, "non-release has positions")
        if self.verdict == "UNRESOLVED":
            require(self.reason == "UNRESOLVED", "uncertain release code")
        else:
            require(self.verdict == "INFEASIBLE" and self.reason in
                    ("MASS", "VOLUME", "DIMENSION", "FLOOR", "NO_PACKING"), "invalid rejection")
        return self.reason, self.stats, None


def _validate(group, kinds, truck):
    def positive(v):
        return type(v) is int and v > 0

    require(len(truck) == 4 and all(positive(v) for v in truck), "invalid vehicle")
    require(group and len({job.number for job in group}) == len(group), "empty or duplicate shipment")
    for job in group:
        require(positive(job.number) and isinstance(job.demand, dict) and job.demand, "invalid ticket")
        for k, n in job.demand.items():
            require(positive(k) and k in kinds and positive(n), "invalid type or quantity")
            t = kinds[k]
            require(len(t) == 6 and all(positive(v) for v in t[:4])
                    and type(t.fragile) is int and t.fragile in (0, 1)
                    and type(t.bearing7) is int and t.bearing7 >= 0, "invalid box")


def check(group, kinds, truck, budget=Budget()):
    """Given ONLY the selected jobs, resolve a physical placement. Do not remove a job."""
    group = tuple(group)
    _validate(group, kinds, truck)
    reason, stats, layout = try_load(group, kinds, truck)
    if reason in ("MASS", "VOLUME", "DIMENSION", "FLOOR"):
        return Result("INFEASIBLE", reason, "BOUND", stats, None, 0, {}, {})
    nodes, details, stages, method = 0, {}, {}, "ORIGINAL"
    if reason == "UNRESOLVED":
        stack = columns(group, kinds, truck)
        shapes = [kinds[k][:2] for k, _ in stack]
        rectangles, stages = witness(shapes, truck.length, truck.width, budget.max_nodes, budget.seed)
        nodes = sum(stages.values())
        require(0 <= nodes <= budget.max_nodes, "invalid node accounting")
        if rectangles is not None:
            method = next(reversed(stages))
        else:
            method = "CP_SAT"
            code, rectangles, details = decide(shapes, truck.length, truck.width,
                                               budget.deterministic_limit, budget.seed)
            if code == "INFEASIBLE":
                return Result("INFEASIBLE", "NO_PACKING", method, stats, None, nodes, details, stages)
            if code == "UNKNOWN":
                return Result("UNRESOLVED", "UNRESOLVED", method, stats, None, nodes, details, stages)
            require(code == "PLACED", "unexpected solver response")
        require(rectangles and len(rectangles) == len(stack), "invalid floor plan")
        layout = []
        for (k, members), (x, y, dx, dy) in zip(stack, rectangles):
            h = kinds[k].height
            for z, ref in enumerate(members):
                layout.append([*ref, x, y, z*h, dx, dy, h])
    else:
        require(reason == "PLACED", "unexpected legacy response")
    orders = {job.number: job.demand for job in group}
    check_layout(Case(truck, 1, kinds, orders, {}), list(orders), layout)
    return Result("PLACED", "PLACED", method, stats, layout, nodes, details, stages)
