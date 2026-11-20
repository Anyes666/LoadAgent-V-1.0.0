"""Block-space 3D packing solver for LoadAgent.

The solver keeps the project rule: deterministic code computes coordinates,
LLM layers may only explain the result. It extends the BLDF idea with a
remaining-space candidate list and a soft unloading-order score.
"""

from __future__ import annotations

import time
import math
from bisect import bisect_left, bisect_right
from copy import deepcopy
from collections import Counter, defaultdict
from dataclasses import dataclass, replace, asdict, field
from typing import Iterable, List, Optional, Tuple

import pandas as pd

from src.loadagent.domain.packing.cargo_classifier import CargoClassifier
from src.loadagent.domain.cargo_geometry import is_cylinder
from src.loadagent.domain.packing.collision import (
    GEOMETRY_EMISSION_DECIMALS,
    aabb_overlap,
    boxes_collide,
)
from src.loadagent.domain.packing.sorting import sort_cargo
from src.loadagent.domain.rules.unload_geometry import unload_block_reason


@dataclass
class _Space:
    x: float
    y: float
    z: float
    l: float
    w: float
    h: float


@dataclass
class _Item:
    cargo_id: str
    length: float
    width: float
    height: float
    weight: float
    unload_seq: int
    can_rotate: bool
    can_stack: bool
    fragile: bool
    order_id: str
    category: str
    cargo_class: str
    load_bearing_adequate: bool = True
    floor_only: bool = False
    loading_unit: dict = field(default_factory=dict)


@dataclass
class _Placement:
    cargo_id: str
    x: float
    y: float
    z: float
    dim_x: float
    dim_y: float
    dim_z: float
    weight: float
    unload_seq: int
    orientation: int
    risk_tags: str = ""
    protected_top: bool = False


def _r006_pair_is_blocked(a: _Placement, b: _Placement) -> bool:
    """Use the same rear-door/upper-cargo dependency as final R006 checking."""
    if a.unload_seq == b.unload_seq:
        return False
    early, late = (a, b) if a.unload_seq < b.unload_seq else (b, a)
    def bounds(p):
        return (p.x, p.x + p.dim_x, p.y, p.y + p.dim_y, p.z, p.z + p.dim_z)
    return unload_block_reason(bounds(early), bounds(late)) is not None


def _r006_candidate_is_blocked(candidate: _Placement, placed: Iterable[_Placement]) -> bool:
    """Mirror RuleEngine R006 for one candidate against existing placements."""
    return any(_r006_pair_is_blocked(candidate, existing) for existing in placed)


def _bool(value, default: bool = True) -> bool:
    if value is None:
        return default
    return str(value).strip().lower() in {"yes", "true", "1", "y"}


def _num(row, key: str, default=0.0) -> float:
    try:
        return float(row.get(key, default) or default)
    except (TypeError, ValueError):
        return float(default)


def _row_to_item(row) -> _Item:
    load_bearing_status = str(row.get("load_bearing_status", "adequate") or "").strip().lower()
    return _Item(
        loading_unit={k:row[k] for k in ("loading_unit_version","packaging_profile","packaging_kind","max_top_kg","max_layers","support_mode","max_gross_kg","height_cm","length_cm","width_cm","weight_kg") if k in row and str(row[k])!="nan"},
        cargo_id=str(row.get("cargo_id", "")),
        length=_num(row, "length_cm"),
        width=_num(row, "width_cm"),
        height=_num(row, "height_cm"),
        weight=_num(row, "weight_kg"),
        unload_seq=int(_num(row, "unload_seq", _num(row, "destination_seq", 0))),
        can_rotate=_bool(row.get("can_rotate", "yes")),
        can_stack=_bool(row.get("can_stack", "yes")),
        fragile=_bool(row.get("fragile", "no"), default=False),
        order_id=str(row.get("order_id", row.get("cargo_id", ""))),
        category=str(row.get("category", "")),
        cargo_class=str(row.get("cargo_class", "M")),
        floor_only=is_cylinder(row.get("shape")),
        load_bearing_adequate=load_bearing_status
        in {
            "adequate",
            "yes",
            "true",
            "ok",
            "sufficient",
            "合格",
            "充足",
        },
    )


def _orientations(item: _Item) -> List[Tuple[float, float, float, int]]:
    candidates = [(item.length, item.width, item.height, 0)]
    if item.loading_unit.get("loading_unit_version")=="loading-unit-plan-v2":
        return [*candidates, (item.width,item.length,item.height,1)] if item.can_rotate and item.width!=item.length else candidates
    if item.can_rotate:
        candidates.extend(
            [
                (item.width, item.length, item.height, 1),
                (item.length, item.height, item.width, 2),
                (item.height, item.length, item.width, 3),
                (item.width, item.height, item.length, 4),
                (item.height, item.width, item.length, 5),
            ]
        )
    seen = set()
    unique = []
    for dims in candidates:
        key = dims[:3]
        if key not in seen:
            seen.add(key)
            unique.append(dims)
    unique.sort(key=lambda item_dims: item_dims[0] * item_dims[1], reverse=True)
    return unique


def _r006_unload_inversion_pairs(
    placements: Iterable[_Placement],
) -> list[tuple[_Placement, _Placement]]:
    """Return the exact placement pairs that violate the current R006 contract."""
    placed = list(placements)
    pairs = []
    for i, a in enumerate(placed):
        for b in placed[i + 1 :]:
            if _r006_pair_is_blocked(a, b):
                pairs.append((a, b))
    return pairs


def count_unload_inversions(placements: Iterable[_Placement]) -> int:
    """Count pairs that violate the current RuleEngine R006 contract."""
    return len(_r006_unload_inversion_pairs(placements))


class _BlockSpacePacker:
    _collision_cell_size = 100.0

    # 堆码稳定性约束（经影子测试验证：装载率不降、孤立高塔清零）
    MAX_STACK_ASPECT_RATIO = 3.0  # 单垛高度 / 底面最小宽
    LATERAL_NEIGHBOR_HEIGHT_RATIO = 0.6  # 邻居高度需 >= 堆顶的 60% 才算侧向支撑
    LATERAL_BONUS_WEIGHT = 0.05  # 侧向接触面积奖励系数
    ISOLATION_PENALTY = 0.5  # 无侧向接触且非底层的孤立惩罚（× 车长）

    def __init__(
        self,
        length: float,
        width: float,
        height: float,
        max_weight: float,
        *,
        protected_top_height_cm: float = 0.0,
        expanded_candidate_positions: bool = False,
    ):
        self.length = length
        self.width = width
        self.height = height
        self.max_weight = max_weight
        self.protected_top_height_cm = max(
            0.0, min(float(protected_top_height_cm or 0.0), self.height)
        )
        self.expanded_candidate_positions = bool(expanded_candidate_positions)
        self.current_weight = 0.0
        self.spaces = [_Space(0.0, 0.0, 0.0, length, width, height)]
        self.placed: List[_Placement] = []
        self.loading_units = {}
        self._collision_grid: dict[tuple[int, int, int], set[int]] = defaultdict(set)
        self._footprint_grid: dict[tuple[int, int], set[int]] = defaultdict(set)
        self._protected_footprint_grid: dict[tuple[int, int], set[int]] = defaultdict(set)
        self._collision_indexed_placement_count = 0
        self.last_unplaced_reason = ""
        self.last_rejection_counts: dict[str, int] = {}
        self.time_budget_exhausted = False
        self.lookahead_candidates_evaluated = 0
        self.lookahead_future_checks = 0

    def _axis_cells(self, low: float, high: float) -> range:
        start = math.floor(low / self._collision_cell_size)
        end = math.floor((high - 1e-9) / self._collision_cell_size)
        return range(start, max(start, end) + 1)

    def _collision_cells(self, x, y, z, dx, dy, dz):
        for ix in self._axis_cells(x, x + dx):
            for iy in self._axis_cells(y, y + dy):
                for iz in self._axis_cells(z, z + dz):
                    yield ix, iy, iz

    def _index_collision_placement(self, index: int) -> None:
        placed = self.placed[index]
        for cell in self._collision_cells(
            placed.x,
            placed.y,
            placed.z,
            placed.dim_x,
            placed.dim_y,
            placed.dim_z,
        ):
            self._collision_grid[cell].add(index)
        for ix in self._axis_cells(placed.x, placed.x + placed.dim_x):
            for iy in self._axis_cells(placed.y, placed.y + placed.dim_y):
                self._footprint_grid[(ix, iy)].add(index)
                if placed.protected_top:
                    self._protected_footprint_grid[(ix, iy)].add(index)
        self._collision_indexed_placement_count = index + 1

    def _index_placement(self, index: int) -> None:
        self._index_collision_placement(index)

    def _rebuild_collision_index(self) -> None:
        self._collision_grid.clear()
        self._footprint_grid.clear()
        self._protected_footprint_grid.clear()
        self._collision_indexed_placement_count = 0
        for index in range(len(self.placed)):
            self._index_collision_placement(index)

    def _ensure_collision_index(self) -> None:
        if self._collision_indexed_placement_count != len(self.placed):
            self._rebuild_collision_index()

    def _collides(self, x, y, z, dx, dy, dz) -> bool:
        self._ensure_collision_index()
        candidate_indices: set[int] = set()
        for cell in self._collision_cells(x, y, z, dx, dy, dz):
            candidate_indices.update(self._collision_grid.get(cell, ()))
        max_x = x + dx
        max_y = y + dy
        max_z = z + dz
        for index in sorted(candidate_indices):
            p = self.placed[index]
            if (
                aabb_overlap(x, max_x, p.x, p.x + p.dim_x)
                and aabb_overlap(y, max_y, p.y, p.y + p.dim_y)
                and aabb_overlap(z, max_z, p.z, p.z + p.dim_z)
            ):
                return True
        return False

    def _nearby_placement_indices(
        self,
        x: float,
        y: float,
        z: float,
        dx: float,
        dy: float,
        dz: float,
        *,
        padding: float = 0.1,
    ) -> List[int]:
        """Return the indexed superset that can touch one candidate box."""
        self._ensure_collision_index()
        margin = max(0.0, float(padding)) + 1e-6
        candidates: set[int] = set()
        for cell in self._collision_cells(
            x - margin,
            y - margin,
            z - margin,
            dx + margin * 2,
            dy + margin * 2,
            dz + margin * 2,
        ):
            candidates.update(self._collision_grid.get(cell, ()))
        return sorted(candidates)

    def _footprint_candidate_indices(self, x, y, dx, dy) -> List[int]:
        self._ensure_collision_index()
        candidates: set[int] = set()
        for ix in self._axis_cells(x, x + dx):
            for iy in self._axis_cells(y, y + dy):
                candidates.update(self._footprint_grid.get((ix, iy), ()))
        return sorted(candidates)

    def _support_areas(self, x, y, z, dx, dy) -> Tuple[float, float]:
        supported = 0.0
        including_protected = 0.0
        for index in self._footprint_candidate_indices(x, y, dx, dy):
            p = self.placed[index]
            if abs((p.z + p.dim_z) - z) > 0.001:
                continue
            ox = max(0.0, min(x + dx, p.x + p.dim_x) - max(x, p.x))
            oy = max(0.0, min(y + dy, p.y + p.dim_y) - max(y, p.y))
            area = ox * oy
            including_protected += area
            if not p.protected_top:
                supported += area
        return supported, including_protected

    def _overlaps_protected_top(self, x, y, z, dx, dy) -> bool:
        """Mirror R005: no later cargo may overlap a protected cargo from above."""
        self._ensure_collision_index()
        if not self._protected_footprint_grid:
            return False
        candidate_indices: set[int] = set()
        for ix in self._axis_cells(x, x + dx):
            for iy in self._axis_cells(y, y + dy):
                candidate_indices.update(self._protected_footprint_grid.get((ix, iy), ()))
        for index in sorted(candidate_indices):
            placed = self.placed[index]
            if z < placed.z + placed.dim_z - 0.1:
                continue
            if aabb_overlap(x, x + dx, placed.x, placed.x + placed.dim_x) and aabb_overlap(
                y, y + dy, placed.y, placed.y + placed.dim_y
            ):
                return True
        return False

    def _supported(self, x, y, z, dx, dy, item: _Item) -> bool:
        if z <= 0.001:
            return True
        required = dx * dy * 0.8
        supported, _ = self._support_areas(x, y, z, dx, dy)
        return supported + 1e-6 >= required

    def _candidate_positions(self, space: _Space, dx, dy, dz):
        xs = {space.x, space.x + space.l - dx}
        ys = {space.y, space.y + space.w - dy}
        if space.l > dx * 2:
            xs.add(space.x + (space.l - dx) / 2)
        if space.w > dy * 2:
            ys.add(space.y + (space.w - dy) / 2)
        if self.expanded_candidate_positions:
            residual_x = space.l - dx
            residual_y = space.w - dy
            if residual_x > 1e-6:
                xs.update({space.x + residual_x * 0.25, space.x + residual_x * 0.75})
            if residual_y > 1e-6:
                ys.update({space.y + residual_y * 0.25, space.y + residual_y * 0.75})
            # A split space can be supported by a box edge that is not one of
            # its original corners. Expose those deterministic edge anchors;
            # every resulting candidate still passes the full hard predicate.
            for placed in self.placed:
                for edge in (placed.x, placed.x + placed.dim_x):
                    if space.x + 1e-6 <= edge <= space.x + space.l - dx - 1e-6:
                        xs.add(edge)
                for edge in (placed.y, placed.y + placed.dim_y):
                    if space.y + 1e-6 <= edge <= space.y + space.w - dy - 1e-6:
                        ys.add(edge)
        zs = {space.z}
        if self.expanded_candidate_positions:
            for placed in self.placed:
                top = placed.z + placed.dim_z
                if space.z + 1e-6 <= top <= space.z + space.h - dz - 1e-6:
                    zs.add(top)
        for x in sorted(v for v in xs if v >= space.x - 1e-6):
            for y in sorted(v for v in ys if v >= space.y - 1e-6):
                for z in sorted(zs):
                    if (
                        x + dx <= space.x + space.l + 1e-6
                        and y + dy <= space.y + space.w + 1e-6
                        and z + dz <= space.z + space.h + 1e-6
                    ):
                        yield x, y, z

    def _lateral_contact_area(self, x, y, z, dx, dy, dz) -> float:
        """候选件四侧与车厢壁/已放置货物的接触面积（cm²）。"""
        contact = 0.0
        # 车厢壁
        if x <= 0.001:
            contact += dy * dz
        if x + dx >= self.length - 0.001:
            contact += dy * dz
        if y <= 0.001:
            contact += dx * dz
        if y + dy >= self.width - 0.001:
            contact += dx * dz
        # 已放置货物
        top = z + dz
        for index in self._nearby_placement_indices(x, y, z, dx, dy, dz):
            p = self.placed[index]
            z_overlap = max(0.0, min(top, p.z + p.dim_z) - max(z, p.z))
            if z_overlap <= 0:
                continue
            # X 面接触
            if abs(x - (p.x + p.dim_x)) < 0.1 or abs(x + dx - p.x) < 0.1:
                oy = max(0.0, min(y + dy, p.y + p.dim_y) - max(y, p.y))
                contact += oy * z_overlap
            # Y 面接触
            if abs(y - (p.y + p.dim_y)) < 0.1 or abs(y + dy - p.y) < 0.1:
                ox = max(0.0, min(x + dx, p.x + p.dim_x) - max(x, p.x))
                contact += ox * z_overlap
        return contact

    def _has_lateral_neighbor(self, x, y, z, dx, dy, stack_top) -> bool:
        """四侧是否有 Z 重叠且高度 >= stack_top*0.6 的相邻货物。"""
        threshold = stack_top * self.LATERAL_NEIGHBOR_HEIGHT_RATIO
        for index in self._nearby_placement_indices(
            x,
            y,
            z,
            dx,
            dy,
            stack_top - z,
        ):
            p = self.placed[index]
            if p.z + p.dim_z < threshold:
                continue
            # Z 区间重叠
            if p.z + p.dim_z <= z + 1e-6 or p.z >= stack_top - 1e-6:
                continue
            # X 面邻接
            x_touch = abs(x - (p.x + p.dim_x)) < 0.1 or abs(x + dx - p.x) < 0.1
            # Y 面邻接
            y_touch = abs(y - (p.y + p.dim_y)) < 0.1 or abs(y + dy - p.y) < 0.1
            if x_touch or y_touch:
                # XY 投影有重叠区间才算真邻接
                oy = max(0.0, min(y + dy, p.y + p.dim_y) - max(y, p.y))
                ox = max(0.0, min(x + dx, p.x + p.dim_x) - max(x, p.x))
                if (x_touch and oy > 0.1) or (y_touch and ox > 0.1):
                    return True
        return False

    def _candidate_rejection(self, item: _Item, x, y, z, dx, dy, dz) -> str | None:
        if x < -1e-6 or y < -1e-6 or z < -1e-6:
            return "boundary_reject"
        if x + dx > self.length + 1e-6 or y + dy > self.width + 1e-6 or z + dz > self.height + 1e-6:
            return "boundary_reject"
        if self.current_weight + item.weight > self.max_weight + 1e-6:
            return "weight_reject"
        if (item.cargo_class == "F" or item.floor_only) and z > 0.001:
            return "floor_only_reject"
        if (
            item.category == "__protected_middle__"
            and self.protected_top_height_cm > 0.0
            and z + dz > self.height - self.protected_top_height_cm + 1e-6
        ):
            return "reserved_top_height"
        if self._collides(x, y, z, dx, dy, dz):
            return "overlap_reject"
        if item.loading_unit.get('loading_unit_version')=='loading-unit-plan-v2':
            from src.loadagent.domain.packing.loading_units import violations
            self.loading_units[item.cargo_id]={'cargo_id':item.cargo_id,**item.loading_unit}
            rows=[asdict(p) for p in self.placed]+[dict(cargo_id=item.cargo_id,x=x,y=y,z=z,dim_x=dx,dim_y=dy,dim_z=dz)]
            if all(p['cargo_id'] in self.loading_units for p in rows):
                errors=violations(rows,list(self.loading_units.values()))
                if errors:return errors[0]['code']
                # Carrier frames/planes use the explicit support, layers and propagated-load contract.
                return None
        if z <= 0.001:
            return None
        if self._overlaps_protected_top(x, y, z, dx, dy):
            return "protected_top_reject"
        required = dx * dy * 0.8
        supported, including_protected = self._support_areas(x, y, z, dx, dy)
        if supported + 1e-6 >= required:
            # 单垛高宽比：非底层、高宽比 > 上限且无侧向邻居 → 拒绝（防孤岛高塔）
            stack_top = z + dz
            base_min = min(dx, dy)
            if base_min > 0:
                aspect = stack_top / base_min
                if aspect > self.MAX_STACK_ASPECT_RATIO:
                    if not self._has_lateral_neighbor(x, y, z, dx, dy, stack_top):
                        return "aspect_ratio_reject"
            return None
        if including_protected + 1e-6 >= required:
            return "protected_top_reject"
        return "support_reject"

    def _can_place(self, item: _Item, x, y, z, dx, dy, dz) -> bool:
        return self._candidate_rejection(item, x, y, z, dx, dy, dz) is None

    def _primary_unplaced_reason(
        self,
        item: _Item,
        rejection_counts: Counter,
        dimension_fit_pairs: int,
    ) -> str:
        vehicle_fit = any(
            dx <= self.length + 1e-6 and dy <= self.width + 1e-6 and dz <= self.height + 1e-6
            for dx, dy, dz, _ in _orientations(item)
        )
        unit_rejects=sorted(code for code,n in rejection_counts.items() if n and code.startswith("UNIT_"))
        if unit_rejects:return unit_rejects[0]
        if not vehicle_fit:
            return "vehicle_dimension_impossible"
        if (
            rejection_counts["weight_reject"]
            and sum(rejection_counts.values()) == rejection_counts["weight_reject"]
        ):
            return "vehicle_weight_limit"
        if rejection_counts["unload_order_reject"]:
            return "r006_unload_block"
        if rejection_counts["reserved_top_height"]:
            return "protected_top_reservation"
        if rejection_counts["protected_top_reject"]:
            return "protected_top_constraint"
        if rejection_counts["floor_only_reject"]:
            return "floor_only_constraint"
        if rejection_counts["support_reject"]:
            return "candidate_exhausted_support"
        if rejection_counts["overlap_reject"]:
            return "candidate_exhausted_collision"
        if dimension_fit_pairs == 0:
            return "no_single_space_fit"
        return "algorithm_not_solved"

    def _score(
        self,
        item: _Item,
        x,
        y,
        z,
        dx,
        dy,
        dz,
        max_seq: int,
        *,
        incremental_inversions: int | None = None,
    ) -> Tuple[float, float, float, float]:
        seq_ratio = (item.unload_seq - 1) / max(max_seq - 1, 1)
        desired_x = (self.length - dx) * seq_ratio
        depth_penalty = abs(x - desired_x)
        # The broad depth-order signal is a placement preference, not an R006
        # violation. Existing-to-existing values are identical for every
        # candidate, so only the new item's incremental values affect ranking.
        if incremental_inversions is None:
            incremental_inversions = 0
            for placed in self.placed:
                if placed.unload_seq < item.unload_seq and placed.x > x + 1e-6:
                    incremental_inversions += 1
                elif item.unload_seq < placed.unload_seq and x > placed.x + 1e-6:
                    incremental_inversions += 1
        inversion_penalty = incremental_inversions * self.length
        waste_penalty = (self.length - (x + dx)) * 0.01
        primary = inversion_penalty + depth_penalty + z * 2.0 + waste_penalty
        # 侧向稳定：接触面积越大越优（邻接奖励），完全孤立且非底层则重罚
        lateral = self._lateral_contact_area(x, y, z, dx, dy, dz)
        primary -= lateral * self.LATERAL_BONUS_WEIGHT
        if lateral < 1e-6 and z > 0.001:
            primary += self.length * self.ISOLATION_PENALTY
        base = (primary, z, y, x)
        if self.protected_top_height_cm > 0.0 and item.cargo_class == "F" and z <= 0.001:
            floor_slots = math.floor(self.length / max(dx, 1e-6)) * math.floor(
                self.width / max(dy, 1e-6)
            )
            return (-float(floor_slots), float(dz), *base)
        if item.category == "__protected_middle__":
            leaves_top = (
                self.protected_top_height_cm <= 0.0
                or z + dz <= self.height - self.protected_top_height_cm + 1e-6
            )
            return (0.0 if leaves_top else 1.0, float(dz), *base)
        if item.cargo_class in {"N", "S"} and self.protected_top_height_cm > 0.0:
            return (-float(z), float(dz), *base)
        return base

    def _inversion_lookup(self, item: _Item):
        lower_sequence_x = sorted(
            placed.x for placed in self.placed if placed.unload_seq < item.unload_seq
        )
        higher_sequence_x = sorted(
            placed.x for placed in self.placed if item.unload_seq < placed.unload_seq
        )

        def count(x: float) -> int:
            return (
                len(lower_sequence_x)
                - bisect_right(lower_sequence_x, x + 1e-6)
                + bisect_left(higher_sequence_x, x - 1e-6)
            )

        return count

    def _candidate_score(
        self,
        item: _Item,
        x,
        y,
        z,
        dx,
        dy,
        dz,
        max_seq: int,
        incremental_inversions: int,
    ) -> tuple:
        score_method = type(self)._score
        if score_method is _BlockSpacePacker._score:
            return self._score(
                item,
                x,
                y,
                z,
                dx,
                dy,
                dz,
                max_seq,
                incremental_inversions=incremental_inversions,
            )
        return self._score(item, x, y, z, dx, dy, dz, max_seq)

    def _split_space(
        self,
        space: _Space,
        x,
        y,
        z,
        dx,
        dy,
        dz,
        deadline: float | None = None,
    ) -> None:
        self.spaces.remove(space)
        # Keep a non-overlapping partition of the entire residual volume.
        # Candidate placement is anchored at space.z, so the five regions are:
        # left/right full slabs, front/back full-height slabs inside the
        # placement's x-span, and the region directly above the placement.
        candidates = [
            _Space(space.x, space.y, space.z, x - space.x, space.w, space.h),
            _Space(x + dx, space.y, space.z, space.x + space.l - (x + dx), space.w, space.h),
            _Space(x, space.y, space.z, dx, y - space.y, space.h),
            _Space(x, y + dy, space.z, dx, space.y + space.w - (y + dy), space.h),
            _Space(x, y, z + dz, dx, dy, space.z + space.h - (z + dz)),
        ]
        for candidate in candidates:
            if candidate.l > 1e-6 and candidate.w > 1e-6 and candidate.h > 1e-6:
                self.spaces.append(candidate)
        self._normalize_spaces(deadline=deadline)

    def _contains_space(self, outer: _Space, inner: _Space) -> bool:
        return (
            outer.x <= inner.x + 1e-6
            and outer.y <= inner.y + 1e-6
            and outer.z <= inner.z + 1e-6
            and outer.x + outer.l >= inner.x + inner.l - 1e-6
            and outer.y + outer.w >= inner.y + inner.w - 1e-6
            and outer.z + outer.h >= inner.z + inner.h - 1e-6
        )

    def _same_space(self, a: _Space, b: _Space) -> bool:
        return (
            abs(a.x - b.x) < 1e-6
            and abs(a.y - b.y) < 1e-6
            and abs(a.z - b.z) < 1e-6
            and abs(a.l - b.l) < 1e-6
            and abs(a.w - b.w) < 1e-6
            and abs(a.h - b.h) < 1e-6
        )

    def _try_merge_pair(self, a: _Space, b: _Space) -> Optional[_Space]:
        if (
            abs(a.y - b.y) < 1e-6
            and abs(a.z - b.z) < 1e-6
            and abs(a.w - b.w) < 1e-6
            and abs(a.h - b.h) < 1e-6
        ):
            if abs(a.x + a.l - b.x) < 1e-6:
                return _Space(a.x, a.y, a.z, a.l + b.l, a.w, a.h)
            if abs(b.x + b.l - a.x) < 1e-6:
                return _Space(b.x, a.y, a.z, a.l + b.l, a.w, a.h)
        if (
            abs(a.x - b.x) < 1e-6
            and abs(a.z - b.z) < 1e-6
            and abs(a.l - b.l) < 1e-6
            and abs(a.h - b.h) < 1e-6
        ):
            if abs(a.y + a.w - b.y) < 1e-6:
                return _Space(a.x, a.y, a.z, a.l, a.w + b.w, a.h)
            if abs(b.y + b.w - a.y) < 1e-6:
                return _Space(a.x, b.y, a.z, a.l, a.w + b.w, a.h)
        if (
            abs(a.x - b.x) < 1e-6
            and abs(a.y - b.y) < 1e-6
            and abs(a.l - b.l) < 1e-6
            and abs(a.w - b.w) < 1e-6
        ):
            if abs(a.z + a.h - b.z) < 1e-6:
                return _Space(a.x, a.y, a.z, a.l, a.w, a.h + b.h)
            if abs(b.z + b.h - a.z) < 1e-6:
                return _Space(a.x, a.y, b.z, a.l, a.w, a.h + b.h)
        return None

    def _build_space_grid(self, spaces: List[_Space]):
        grid: dict[tuple[int, int, int], set[int]] = defaultdict(set)
        for index, space in enumerate(spaces):
            for cell in self._collision_cells(
                space.x,
                space.y,
                space.z,
                space.l,
                space.w,
                space.h,
            ):
                grid[cell].add(index)
        return grid

    def _space_indices_at_point(self, grid, x: float, y: float, z: float) -> set[int]:
        cell = (
            math.floor(x / self._collision_cell_size),
            math.floor(y / self._collision_cell_size),
            math.floor(z / self._collision_cell_size),
        )
        return set(grid.get(cell, ()))

    def _merge_candidate_indices(self, space: _Space, grid) -> List[int]:
        epsilon = 1e-7
        center_x = space.x + space.l / 2
        center_y = space.y + space.w / 2
        center_z = space.z + space.h / 2
        points = (
            (space.x - epsilon, center_y, center_z),
            (space.x + space.l + epsilon, center_y, center_z),
            (center_x, space.y - epsilon, center_z),
            (center_x, space.y + space.w + epsilon, center_z),
            (center_x, center_y, space.z - epsilon),
            (center_x, center_y, space.z + space.h + epsilon),
        )
        candidates: set[int] = set()
        for point in points:
            candidates.update(self._space_indices_at_point(grid, *point))
        return sorted(candidates)

    def _normalize_spaces(self, deadline: float | None = None) -> None:
        """Prune contained spaces and merge exactly adjacent boxes."""
        spaces = [s for s in self.spaces if s.l > 1e-6 and s.w > 1e-6 and s.h > 1e-6]
        changed = True
        while changed:
            if deadline is not None and time.monotonic() >= deadline:
                self.time_budget_exhausted = True
                break
            changed = False
            pruned = []
            space_grid = self._build_space_grid(spaces)
            for idx, space in enumerate(spaces):
                if deadline is not None and time.monotonic() >= deadline:
                    self.time_budget_exhausted = True
                    break
                center = (
                    space.x + space.l / 2,
                    space.y + space.w / 2,
                    space.z + space.h / 2,
                )
                candidate_indices = sorted(self._space_indices_at_point(space_grid, *center))
                contained = any(
                    idx != j
                    and self._contains_space(spaces[j], space)
                    and (not self._same_space(spaces[j], space) or j < idx)
                    for j in candidate_indices
                )
                if not contained:
                    pruned.append(space)
                else:
                    changed = True
            if self.time_budget_exhausted:
                break
            spaces = pruned

            if changed:
                space_grid = self._build_space_grid(spaces)
            for i, a in enumerate(spaces):
                if deadline is not None and time.monotonic() >= deadline:
                    self.time_budget_exhausted = True
                    break
                merged = None
                merge_j = -1
                for j in self._merge_candidate_indices(a, space_grid):
                    if j <= i:
                        continue
                    merged = self._try_merge_pair(a, spaces[j])
                    if merged is not None:
                        merge_j = j
                        break
                if merged is not None:
                    spaces = [s for k, s in enumerate(spaces) if k not in (i, merge_j)] + [merged]
                    changed = True
                    break
            if self.time_budget_exhausted:
                break

        self.spaces = sorted(spaces, key=lambda s: (s.z, -s.l * s.w, s.x, s.y))

    @staticmethod
    def _item_is_protected(item: _Item) -> bool:
        return bool(
            item.cargo_class in {"N", "S"}
            or item.fragile
            or not item.can_stack
            or not item.load_bearing_adequate
        )

    def _candidate_records(
        self,
        item: _Item,
        max_seq: int,
        enforce_r006_during_placement: bool = False,
        deadline: float | None = None,
    ) -> tuple[list[tuple[tuple[float, float, float, float], int, _Placement]], Counter, int, bool]:
        """Enumerate legal placements once, retaining the owning space index.

        The normal greedy path and the bounded lookahead path must inspect the
        same legality predicate.  Keeping this enumeration deterministic also
        makes a timeout return a checked candidate instead of an invented one.
        """
        records = []
        rejection_counts: Counter[str] = Counter()
        dimension_fit_pairs = 0
        seen: set[tuple[float, float, float, float, float, float]] = set()
        orientations = _orientations(item)
        inversion_counts: dict[float, int] = {}
        inversion_count = self._inversion_lookup(item)
        for space_index, space in enumerate(list(self.spaces)):
            if deadline is not None and time.monotonic() >= deadline:
                self.time_budget_exhausted = True
                return records, rejection_counts, dimension_fit_pairs, True
            for dx, dy, dz, orient in orientations:
                if dx > space.l + 1e-6 or dy > space.w + 1e-6 or dz > space.h + 1e-6:
                    continue
                dimension_fit_pairs += 1
                for x, y, z in self._candidate_positions(space, dx, dy, dz):
                    if deadline is not None and time.monotonic() >= deadline:
                        self.time_budget_exhausted = True
                        return records, rejection_counts, dimension_fit_pairs, True
                    key = (x, y, z, dx, dy, dz)
                    if key in seen:
                        continue
                    seen.add(key)
                    rejected = self._candidate_rejection(item, x, y, z, dx, dy, dz)
                    if rejected is not None:
                        rejection_counts[rejected] += 1
                        continue
                    candidate = _Placement(
                        item.cargo_id,
                        x,
                        y,
                        z,
                        dx,
                        dy,
                        dz,
                        item.weight,
                        item.unload_seq,
                        orient,
                    )
                    if enforce_r006_during_placement and _r006_candidate_is_blocked(
                        candidate, self.placed
                    ):
                        rejection_counts["unload_order_reject"] += 1
                        continue
                    inversions = inversion_counts.get(x)
                    if inversions is None:
                        inversions = inversion_count(x)
                        inversion_counts[x] = inversions
                    records.append(
                        (
                            self._candidate_score(
                                item,
                                x,
                                y,
                                z,
                                dx,
                                dy,
                                dz,
                                max_seq,
                                inversions,
                            ),
                            space_index,
                            candidate,
                        )
                    )
        return records, rejection_counts, dimension_fit_pairs, False

    def _commit_placement(
        self,
        item: _Item,
        placement: _Placement,
        space_index: int,
        deadline: float | None = None,
    ) -> None:
        if self._item_is_protected(item):
            placement.risk_tags = "protected_top"
            placement.protected_top = True
        self.placed.append(placement)
        self._index_placement(len(self.placed) - 1)
        self.current_weight += item.weight
        self._split_space(
            self.spaces[space_index],
            placement.x,
            placement.y,
            placement.z,
            placement.dim_x,
            placement.dim_y,
            placement.dim_z,
            deadline=deadline,
        )

    def _has_legal_placement(
        self,
        item: _Item,
        enforce_r006_during_placement: bool = False,
        deadline: float | None = None,
    ) -> bool:
        """Cheap feasibility probe used only for bounded future lookahead."""
        for space in list(self.spaces):
            if deadline is not None and time.monotonic() >= deadline:
                self.time_budget_exhausted = True
                return False
            for dx, dy, dz, orient in _orientations(item):
                if dx > space.l + 1e-6 or dy > space.w + 1e-6 or dz > space.h + 1e-6:
                    continue
                for x, y, z in self._candidate_positions(space, dx, dy, dz):
                    if deadline is not None and time.monotonic() >= deadline:
                        self.time_budget_exhausted = True
                        return False
                    if self._candidate_rejection(item, x, y, z, dx, dy, dz) is not None:
                        continue
                    candidate = _Placement(
                        item.cargo_id,
                        x,
                        y,
                        z,
                        dx,
                        dy,
                        dz,
                        item.weight,
                        item.unload_seq,
                        orient,
                    )
                    if enforce_r006_during_placement and _r006_candidate_is_blocked(
                        candidate, self.placed
                    ):
                        continue
                    return True
        return False

    def place_with_lookahead(
        self,
        item: _Item,
        max_seq: int,
        future_items: list[_Item],
        *,
        future_limit: int,
        candidate_limit: int,
        enforce_r006_during_placement: bool = False,
        deadline: float | None = None,
    ) -> Optional[_Placement]:
        """Choose among a small legal shortlist by preserving future fit.

        This is deliberately bounded: it never searches an unbounded tree and
        every committed placement has already passed the same hard checks as
        ``place``.  On timeout it commits the best evaluated safe candidate.
        """
        self.last_unplaced_reason = ""
        self.last_rejection_counts = {}
        records, rejection_counts, dimension_fit_pairs, timed_out = self._candidate_records(
            item,
            max_seq,
            enforce_r006_during_placement,
            deadline,
        )
        self.last_rejection_counts = dict(rejection_counts)
        if not records:
            if timed_out:
                self.last_unplaced_reason = "time_budget_exhausted"
            else:
                self.last_unplaced_reason = self._primary_unplaced_reason(
                    item, rejection_counts, dimension_fit_pairs
                )
            return None

        shortlist = sorted(records, key=lambda value: (value[0], value[1]))[
            : max(int(candidate_limit), 1)
        ]
        future = sorted(
            future_items,
            key=lambda value: (
                value.cargo_class not in {"F", "N", "S"},
                len(_orientations(value)),
                -max(value.length, value.width, value.height),
                -(value.length * value.width * value.height),
                value.cargo_id,
            ),
        )[: max(int(future_limit), 0)]

        evaluated: list[tuple[int, tuple[float, float, float, float], int, _Placement]] = []
        for score, space_index, candidate in shortlist:
            if deadline is not None and time.monotonic() >= deadline:
                self.time_budget_exhausted = True
                break
            trial = deepcopy(self)
            trial_candidate = deepcopy(candidate)
            trial._commit_placement(
                item,
                trial_candidate,
                space_index,
                deadline=None,
            )
            preserved = 0
            for future_item in future:
                if deadline is not None and time.monotonic() >= deadline:
                    self.time_budget_exhausted = True
                    break
                self.lookahead_future_checks += 1
                if trial._has_legal_placement(
                    future_item,
                    enforce_r006_during_placement,
                    deadline=None,
                ):
                    preserved += 1
            evaluated.append((-preserved, score, space_index, candidate))
            self.lookahead_candidates_evaluated += 1
            if self.time_budget_exhausted:
                break

        if not evaluated:
            self.last_unplaced_reason = "time_budget_exhausted"
            return None
        _, _, space_index, chosen = min(evaluated, key=lambda value: (value[0], value[1], value[2]))
        self._commit_placement(item, chosen, space_index, deadline=deadline)
        return chosen

    def place(
        self,
        item: _Item,
        max_seq: int,
        enforce_r006_during_placement: bool = False,
        deadline: float | None = None,
    ) -> Optional[_Placement]:
        best = None
        best_space = None
        best_score = None
        self.last_unplaced_reason = ""
        self.last_rejection_counts = {}
        rejection_counts: Counter[str] = Counter()
        dimension_fit_pairs = 0
        orientations = _orientations(item)
        inversion_counts: dict[float, int] = {}
        inversion_count = self._inversion_lookup(item)
        for space in list(self.spaces):
            if deadline is not None and time.monotonic() >= deadline:
                self.last_unplaced_reason = "time_budget_exhausted"
                return None
            for dx, dy, dz, orient in orientations:
                if dx > space.l + 1e-6 or dy > space.w + 1e-6 or dz > space.h + 1e-6:
                    continue
                dimension_fit_pairs += 1
                for x, y, z in self._candidate_positions(space, dx, dy, dz):
                    rejected = self._candidate_rejection(item, x, y, z, dx, dy, dz)
                    if rejected is not None:
                        rejection_counts[rejected] += 1
                        continue
                    candidate = _Placement(
                        item.cargo_id,
                        x,
                        y,
                        z,
                        dx,
                        dy,
                        dz,
                        item.weight,
                        item.unload_seq,
                        orient,
                    )
                    if enforce_r006_during_placement and _r006_candidate_is_blocked(
                        candidate, self.placed
                    ):
                        rejection_counts["unload_order_reject"] += 1
                        continue
                    inversions = inversion_counts.get(x)
                    if inversions is None:
                        inversions = inversion_count(x)
                        inversion_counts[x] = inversions
                    score = self._candidate_score(
                        item,
                        x,
                        y,
                        z,
                        dx,
                        dy,
                        dz,
                        max_seq,
                        inversions,
                    )
                    if best_score is None or score < best_score:
                        best_score = score
                        best_space = space
                        best = _Placement(
                            item.cargo_id, x, y, z, dx, dy, dz, item.weight, item.unload_seq, orient
                        )
        if best is None or best_space is None:
            self.last_rejection_counts = dict(rejection_counts)
            self.last_unplaced_reason = self._primary_unplaced_reason(
                item,
                rejection_counts,
                dimension_fit_pairs,
            )
            return None
        if (
            item.cargo_class in {"N", "S"}
            or item.fragile
            or not item.can_stack
            or not item.load_bearing_adequate
        ):
            best.risk_tags = "protected_top"
            best.protected_top = True
        self.placed.append(best)
        self._index_placement(len(self.placed) - 1)
        self.current_weight += item.weight
        if deadline is None:
            self._split_space(
                best_space,
                best.x,
                best.y,
                best.z,
                best.dim_x,
                best.dim_y,
                best.dim_z,
            )
        else:
            self._split_space(
                best_space,
                best.x,
                best.y,
                best.z,
                best.dim_x,
                best.dim_y,
                best.dim_z,
                deadline=deadline,
            )
        return best


class BlockSpaceSolver:
    """Remaining-space solver with unload-order soft scoring."""

    def _solve_protected_staged(
        self,
        cargo_df: pd.DataFrame,
        vehicle_row: dict,
        config: dict,
        *,
        deadline: float | None,
        started_at: float,
    ) -> dict:
        """Place floor/protected cargo first, then retry deferred middle cargo.

        This is a bounded deterministic policy, not a global optimum claim. A
        selected middle layer is kept below the reserved top band until the
        protected cargo has been placed. Deferred middle cargo may use the
        remaining top space only after that point.
        """
        unload_seq = pd.to_numeric(cargo_df.get("unload_seq"), errors="coerce")
        enforce_r006 = bool(
            config.get("enforce_r006_during_placement", True) is True
            and "unload_seq" in cargo_df
            and unload_seq.notna().all()
            and unload_seq.nunique(dropna=True) > 1
        )
        classified_df = CargoClassifier(
            heavy_threshold_kg=config.get("heavy_threshold_kg", 200)
        ).classify(cargo_df)
        try:
            sorted_df = sort_cargo(
                classified_df,
                config.get("sorting_strategy", "protected_layers"),
                vehicle_row=vehicle_row,
            )
        except ValueError:
            sorted_df = sort_cargo(classified_df, "protected_layers", vehicle_row=vehicle_row)
        items = [_row_to_item(row) for _, row in sorted_df.iterrows()]
        max_seq = max((item.unload_seq for item in items), default=0)

        try:
            reservation = float(config.get("protected_top_height_cm", 100.0))
        except (TypeError, ValueError):
            reservation = 100.0
        if not math.isfinite(reservation) or reservation < 0:
            return {
                "status": "failed",
                "result": [],
                "unplaced": [],
                "metrics": {"solver": "block_space_protected_staged", "item_count_placed": 0},
                "message": "invalid_protected_top_height",
                "time_budget_exhausted": False,
            }
        vehicle_height = float(vehicle_row.get("inner_height_cm", 1) or 1)
        reservation = min(reservation, vehicle_height)
        expanded = config.get("expanded_candidate_positions", True)
        if not isinstance(expanded, bool):
            return {
                "status": "failed",
                "result": [],
                "unplaced": [],
                "metrics": {"solver": "block_space_protected_staged", "item_count_placed": 0},
                "message": "invalid_expanded_candidate_positions",
                "time_budget_exhausted": False,
            }
        packer = _BlockSpacePacker(
            float(vehicle_row.get("inner_length_cm", 1)),
            float(vehicle_row.get("inner_width_cm", 1)),
            vehicle_height,
            float(vehicle_row.get("max_weight_kg", 999999)),
            protected_top_height_cm=reservation,
            expanded_candidate_positions=expanded,
        )

        floor_items = [item for item in items if item.cargo_class == "F"]
        middle_items = [item for item in items if item.category == "__protected_middle__"]
        protected_items = [
            item
            for item in items
            if item.cargo_class != "F"
            and item.category != "__protected_middle__"
            and packer._item_is_protected(item)
        ]
        rest_items = [
            item
            for item in items
            if item.cargo_class != "F"
            and item.category != "__protected_middle__"
            and not packer._item_is_protected(item)
        ]
        deferred: list[_Item] = []
        final_unplaced: dict[str, str] = {}
        time_budget_exhausted = False

        def deadline_hit() -> bool:
            nonlocal time_budget_exhausted
            if deadline is not None and time.monotonic() >= deadline:
                time_budget_exhausted = True
                return True
            return False

        def place(item: _Item) -> bool:
            nonlocal time_budget_exhausted
            if deadline_hit():
                return False
            if item.length <= 0 or item.width <= 0 or item.height <= 0:
                final_unplaced[item.cargo_id] = "invalid_dimensions"
                return False
            placement = packer.place(
                item,
                max_seq,
                enforce_r006,
                deadline=deadline,
            )
            if packer.time_budget_exhausted:
                time_budget_exhausted = True
            return placement is not None

        for item in floor_items:
            if not place(item) and not time_budget_exhausted:
                final_unplaced[item.cargo_id] = (
                    packer.last_unplaced_reason or "algorithm_not_solved"
                )
        for item in middle_items:
            if not place(item):
                deferred.append(item)
        for item in protected_items:
            if not place(item) and not time_budget_exhausted:
                final_unplaced[item.cargo_id] = (
                    packer.last_unplaced_reason or "algorithm_not_solved"
                )
        for item in deferred:
            retry_item = replace(item, category="__protected_retry__")
            if not place(retry_item) and not time_budget_exhausted:
                final_unplaced[item.cargo_id] = (
                    packer.last_unplaced_reason or "algorithm_not_solved"
                )
        for item in rest_items:
            if not place(item) and not time_budget_exhausted:
                final_unplaced[item.cargo_id] = (
                    packer.last_unplaced_reason or "algorithm_not_solved"
                )

        placed_ids = {placement.cargo_id for placement in packer.placed}
        if time_budget_exhausted:
            for item in items:
                if item.cargo_id not in placed_ids:
                    final_unplaced[item.cargo_id] = "time_budget_exhausted"
        else:
            for item in items:
                if item.cargo_id not in placed_ids and item.cargo_id not in final_unplaced:
                    final_unplaced[item.cargo_id] = "algorithm_not_solved"

        records = []
        for sequence, placement in enumerate(packer.placed, start=1):
            records.append(
                {
                    "vehicle_id": vehicle_row.get("vehicle_id", "V000"),
                    "cargo_id": placement.cargo_id,
                    "x": round(placement.x, GEOMETRY_EMISSION_DECIMALS),
                    "y": round(placement.y, GEOMETRY_EMISSION_DECIMALS),
                    "z": round(placement.z, GEOMETRY_EMISSION_DECIMALS),
                    "orientation": placement.orientation,
                    "dim_x": placement.dim_x,
                    "dim_y": placement.dim_y,
                    "dim_z": placement.dim_z,
                    "load_seq": sequence,
                    "risk_tags": placement.risk_tags,
                }
            )
        inversion_pairs = _r006_unload_inversion_pairs(packer.placed)
        inversion_ids = {placement.cargo_id for pair in inversion_pairs for placement in pair}
        for record in records:
            if record["cargo_id"] in inversion_ids:
                record["risk_tags"] = ",".join(
                    filter(
                        None,
                        [
                            record.get("risk_tags", ""),
                            "unload_inversion",
                        ],
                    )
                )
        unplaced = [
            {"cargo_id": item.cargo_id, "unplaced_reason": final_unplaced[item.cargo_id]}
            for item in items
            if item.cargo_id in final_unplaced and item.cargo_id not in placed_ids
        ]
        reason_counts = Counter(row["unplaced_reason"] for row in unplaced)
        total_volume = (
            float(vehicle_row.get("inner_length_cm", 1))
            * float(vehicle_row.get("inner_width_cm", 1))
            * float(vehicle_row.get("inner_height_cm", 1))
        )
        used_volume = sum(p.dim_x * p.dim_y * p.dim_z for p in packer.placed)
        response = {
            "status": "partial" if unplaced else "ok",
            "result": records,
            "unplaced": unplaced,
            "metrics": {
                "volume_utilization": round(used_volume / total_volume, 4)
                if total_volume > 0
                else 0.0,
                "weight_utilization": round(
                    packer.current_weight / max(packer.max_weight, 0.01), 4
                ),
                "item_count_placed": len(records),
                "item_count_total": len(items),
                "unload_inversion_count": len(inversion_pairs),
                "r006_placement_enforced": enforce_r006,
                "unplaced_reason_counts": dict(sorted(reason_counts.items())),
                "elapsed_ms": round((time.time() - started_at) * 1000),
                "solver": "block_space_protected_staged",
                "packing_strategy": "protected_staged",
                "protected_top_height_cm": reservation,
                "expanded_candidate_positions": expanded,
                "deferred_middle_count": len(deferred),
                "retried_middle_placed_count": sum(
                    item.cargo_id in placed_ids for item in deferred
                ),
            },
            "message": "",
        }
        if time_budget_exhausted:
            response["metrics"]["time_budget_exhausted"] = True
            response.update(
                {
                    "warnings": ["time_budget_exhausted"],
                    "time_budget_exhausted": True,
                    "result_is_incumbent": False,
                    "completed_post_check": False,
                    "safe_incumbent_found": False,
                    "unchecked_incumbents_returned": 0,
                }
            )
        return response

    def solve(self, cargo_df: pd.DataFrame, vehicle_row: dict, config: dict = None) -> dict:
        t0 = time.time()
        config = config or {}
        raw_budget = config.get("time_budget_seconds")
        if raw_budget is not None and (
            isinstance(raw_budget, bool)
            or not isinstance(raw_budget, (int, float))
            or not math.isfinite(float(raw_budget))
            or float(raw_budget) <= 0
        ):
            return {
                "status": "failed",
                "result": [],
                "unplaced": [],
                "metrics": {"solver": "block_space", "item_count_placed": 0},
                "message": "invalid_time_budget",
                "time_budget_exhausted": False,
            }
        deadline = None if raw_budget is None else time.monotonic() + float(raw_budget)
        packing_strategy = str(config.get("packing_strategy", "")).strip().lower()
        if packing_strategy in {"protected_staged", "staged_retry"}:
            staged_config = dict(config)
            staged_config.setdefault("sorting_strategy", "protected_layers")
            return self._solve_protected_staged(
                cargo_df,
                vehicle_row,
                staged_config,
                deadline=deadline,
                started_at=t0,
            )
        sorting_strategy = config.get("sorting_strategy", "destination_lifo")
        unload_seq = pd.to_numeric(cargo_df.get("unload_seq"), errors="coerce")
        # 默认开启 enforce_r006_during_placement：侧向稳定约束会让排布更紧凑，
        # 必须同步限制卸货顺序，否则 R006 倒箱违规会增多（影子测试验证）。
        enforce_r006_requested = config.get("enforce_r006_during_placement", True)
        enforce_r006_during_placement = bool(
            enforce_r006_requested is True
            and "unload_seq" in cargo_df
            and unload_seq.notna().all()
            and unload_seq.nunique(dropna=True) > 1
        )
        classified_df = CargoClassifier(
            heavy_threshold_kg=config.get("heavy_threshold_kg", 200)
        ).classify(cargo_df)
        try:
            sorted_df = sort_cargo(classified_df, sorting_strategy, vehicle_row=vehicle_row)
        except ValueError:
            sorted_df = sort_cargo(classified_df, "default", vehicle_row=vehicle_row)

        items = [_row_to_item(row) for _, row in sorted_df.iterrows()]
        max_seq = max((item.unload_seq for item in items), default=0)
        try:
            lookahead_future_limit = int(config.get("lookahead_future_limit", 0) or 0)
            lookahead_candidate_limit = int(config.get("lookahead_candidate_limit", 4) or 4)
            lookahead_min_cargo = int(config.get("lookahead_min_cargo", 0) or 0)
        except (TypeError, ValueError):
            return {
                "status": "failed",
                "result": [],
                "unplaced": [],
                "metrics": {"solver": "block_space", "item_count_placed": 0},
                "message": "invalid_lookahead_config",
                "time_budget_exhausted": False,
            }
        if lookahead_future_limit < 0 or lookahead_candidate_limit < 1 or lookahead_min_cargo < 0:
            return {
                "status": "failed",
                "result": [],
                "unplaced": [],
                "metrics": {"solver": "block_space", "item_count_placed": 0},
                "message": "invalid_lookahead_config",
                "time_budget_exhausted": False,
            }
        lookahead_enabled = bool(
            lookahead_future_limit > 0 and len(items) >= lookahead_min_cargo and len(items) > 1
        )
        packer = _BlockSpacePacker(
            float(vehicle_row.get("inner_length_cm", 1)),
            float(vehicle_row.get("inner_width_cm", 1)),
            float(vehicle_row.get("inner_height_cm", 1)),
            float(vehicle_row.get("max_weight_kg", 999999)),
        )

        unplaced = []
        unplaced_reason_counts: Counter[str] = Counter()
        time_budget_exhausted = False
        for item_index, item in enumerate(items):
            if deadline is not None and time.monotonic() >= deadline:
                time_budget_exhausted = True
                for pending in items[item_index:]:
                    unplaced.append(
                        {
                            "cargo_id": pending.cargo_id,
                            "unplaced_reason": "time_budget_exhausted",
                        }
                    )
                    unplaced_reason_counts["time_budget_exhausted"] += 1
                break
            if item.length <= 0 or item.width <= 0 or item.height <= 0:
                unplaced.append(
                    {"cargo_id": item.cargo_id, "unplaced_reason": "invalid_dimensions"}
                )
                unplaced_reason_counts["invalid_dimensions"] += 1
                continue
            if lookahead_enabled:
                placement = packer.place_with_lookahead(
                    item,
                    max_seq,
                    items[item_index + 1 :],
                    future_limit=lookahead_future_limit,
                    candidate_limit=lookahead_candidate_limit,
                    enforce_r006_during_placement=enforce_r006_during_placement,
                    deadline=deadline,
                )
            elif deadline is None:
                placement = packer.place(item, max_seq, enforce_r006_during_placement)
            else:
                placement = packer.place(
                    item,
                    max_seq,
                    enforce_r006_during_placement,
                    deadline=deadline,
                )
            if placement is not None and packer.time_budget_exhausted:
                time_budget_exhausted = True
                for pending in items[item_index + 1 :]:
                    unplaced.append(
                        {
                            "cargo_id": pending.cargo_id,
                            "unplaced_reason": "time_budget_exhausted",
                        }
                    )
                    unplaced_reason_counts["time_budget_exhausted"] += 1
                break
            if placement is None:
                reason = packer.last_unplaced_reason or "algorithm_not_solved"
                if reason == "time_budget_exhausted":
                    time_budget_exhausted = True
                    for pending in items[item_index:]:
                        unplaced.append(
                            {
                                "cargo_id": pending.cargo_id,
                                "unplaced_reason": reason,
                            }
                        )
                        unplaced_reason_counts[reason] += 1
                    break
                unplaced.append(
                    {
                        "cargo_id": item.cargo_id,
                        "unplaced_reason": reason,
                    }
                )
                unplaced_reason_counts[reason] += 1

        records = []
        for seq, p in enumerate(packer.placed, start=1):
            records.append(
                {
                    "vehicle_id": vehicle_row.get("vehicle_id", "V000"),
                    "cargo_id": p.cargo_id,
                    "x": round(p.x, GEOMETRY_EMISSION_DECIMALS),
                    "y": round(p.y, GEOMETRY_EMISSION_DECIMALS),
                    "z": round(p.z, GEOMETRY_EMISSION_DECIMALS),
                    "orientation": p.orientation,
                    "dim_x": p.dim_x,
                    "dim_y": p.dim_y,
                    "dim_z": p.dim_z,
                    "load_seq": seq,
                    "risk_tags": p.risk_tags,
                }
            )

        total_volume = (
            float(vehicle_row.get("inner_length_cm", 1))
            * float(vehicle_row.get("inner_width_cm", 1))
            * float(vehicle_row.get("inner_height_cm", 1))
        )
        used_volume = sum(p.dim_x * p.dim_y * p.dim_z for p in packer.placed)
        inversion_pairs = _r006_unload_inversion_pairs(packer.placed)
        inversions = len(inversion_pairs)
        if inversions:
            participant_ids = {placement.cargo_id for pair in inversion_pairs for placement in pair}
            for record in records:
                if record["cargo_id"] in participant_ids:
                    record["risk_tags"] = ",".join(
                        filter(
                            None,
                            [
                                record.get("risk_tags", ""),
                                "unload_inversion",
                            ],
                        )
                    )

        response = {
            "status": "partial" if time_budget_exhausted or unplaced else "ok",
            "result": records,
            "unplaced": unplaced,
            "metrics": {
                "volume_utilization": round(used_volume / total_volume, 4)
                if total_volume > 0
                else 0.0,
                "weight_utilization": round(
                    packer.current_weight / max(packer.max_weight, 0.01), 4
                ),
                "item_count_placed": len(records),
                "item_count_total": len(records) + len(unplaced),
                "unload_inversion_count": inversions,
                "r006_placement_enforced": enforce_r006_during_placement,
                "unplaced_reason_counts": dict(sorted(unplaced_reason_counts.items())),
                "elapsed_ms": round((time.time() - t0) * 1000),
                "solver": "block_space",
                "lookahead_enabled": lookahead_enabled,
                "lookahead_future_limit": lookahead_future_limit,
                "lookahead_candidate_limit": lookahead_candidate_limit,
                "lookahead_candidates_evaluated": packer.lookahead_candidates_evaluated,
                "lookahead_future_checks": packer.lookahead_future_checks,
            },
            "message": "",
        }
        if time_budget_exhausted:
            response["metrics"]["time_budget_exhausted"] = True
            response.update(
                {
                    "warnings": ["time_budget_exhausted"],
                    "time_budget_exhausted": True,
                    "result_is_incumbent": False,
                    "completed_post_check": False,
                    "safe_incumbent_found": False,
                    "unchecked_incumbents_returned": 0,
                }
            )
        return response
