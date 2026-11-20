"""Deterministic candidate-block generation for future BlockSpace search."""

from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import date, datetime
from typing import Any, Iterable

import pandas as pd

from src.cargo_classifier import CargoClassifier


REQUIRED_CARGO_COLUMNS = {
    "cargo_id",
    "length_cm",
    "width_cm",
    "height_cm",
    "weight_kg",
}
REQUIRED_VEHICLE_FIELDS = {
    "inner_length_cm",
    "inner_width_cm",
    "inner_height_cm",
    "max_weight_kg",
}


@dataclass
class BlockCandidate:
    block_id: str
    cargo_ids: list[str]
    cargo_items: list[dict]
    total_length: float
    total_width: float
    total_height: float
    total_weight: float
    volume: float
    category_summary: dict[str, int]
    constraints: dict[str, Any]

    def to_dict(self) -> dict:
        return asdict(self)


def _json_value(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if hasattr(value, "item"):
        return value.item()
    return str(value)


def _is_rotatable(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"yes", "true", "1", "y"}


class BlockCandidateGenerator:
    """Generate filtered block alternatives without placing any cargo."""

    def __init__(self, heavy_threshold_kg: float = 200):
        self.heavy_threshold_kg = float(heavy_threshold_kg)

    @staticmethod
    def _empty_result() -> dict:
        return {
            "status": "ok",
            "errors": [],
            "warnings": [],
            "candidates": [],
            "rejected": [],
        }

    def generate(
        self,
        cargo_df: pd.DataFrame,
        vehicle_row: dict,
        config: dict | None = None,
    ) -> dict:
        config = config or {}
        if cargo_df.empty:
            return self._empty_result()

        missing_cargo = sorted(REQUIRED_CARGO_COLUMNS - set(cargo_df.columns))
        missing_vehicle = sorted(REQUIRED_VEHICLE_FIELDS - set(vehicle_row))
        errors = []
        if missing_cargo:
            errors.append(f"missing_cargo_columns: {','.join(missing_cargo)}")
        if missing_vehicle:
            errors.append(f"missing_vehicle_fields: {','.join(missing_vehicle)}")
        if errors:
            return {
                **self._empty_result(),
                "status": "blocked",
                "errors": errors,
            }

        classified = CargoClassifier(
            config.get("heavy_threshold_kg", self.heavy_threshold_kg)
        ).classify(cargo_df)
        classified = classified.copy()
        classified["_source_index"] = range(len(classified))
        for column in ("length_cm", "width_cm", "height_cm", "weight_kg"):
            classified[column] = pd.to_numeric(classified[column], errors="coerce")
        invalid = classified[
            classified[["length_cm", "width_cm", "height_cm"]].le(0).any(axis=1)
            | classified[["length_cm", "width_cm", "height_cm", "weight_kg"]].isna().any(axis=1)
            | classified["weight_kg"].lt(0)
        ]
        if not invalid.empty:
            return {
                **self._empty_result(),
                "status": "blocked",
                "errors": [
                    "invalid_cargo_geometry_or_weight: "
                    + ",".join(invalid["cargo_id"].astype(str))
                ],
            }
        if classified["cargo_id"].astype(str).duplicated().any():
            return {
                **self._empty_result(),
                "status": "blocked",
                "errors": ["cargo_id_must_be_unique"],
            }

        try:
            vehicle_limits = {
                key: float(vehicle_row[key]) for key in REQUIRED_VEHICLE_FIELDS
            }
            configured_limit = config.get("max_block_weight_kg")
            if configured_limit is not None:
                configured_limit = float(configured_limit)
        except (TypeError, ValueError):
            return {
                **self._empty_result(),
                "status": "blocked",
                "errors": ["vehicle_or_block_weight_limit_must_be_numeric"],
            }
        if any(value <= 0 for value in vehicle_limits.values()):
            return {
                **self._empty_result(),
                "status": "blocked",
                "errors": ["vehicle_limits_must_be_positive"],
            }
        max_block_weight = vehicle_limits["max_weight_kg"]
        if configured_limit is not None:
            if configured_limit <= 0:
                return {
                    **self._empty_result(),
                    "status": "blocked",
                    "errors": ["max_block_weight_kg_must_be_positive"],
                }
            max_block_weight = min(max_block_weight, configured_limit)

        candidates = []
        rejected = []
        evaluated_sets: set[frozenset[str]] = set()
        for basis, basis_value, group in self._groups(classified):
            cargo_set = frozenset(group["cargo_id"].astype(str))
            if len(cargo_set) < 2 or cargo_set in evaluated_sets:
                continue
            evaluated_sets.add(cargo_set)
            candidate, reason = self._build_candidate(
                basis,
                basis_value,
                group.sort_values("_source_index"),
                vehicle_limits,
                max_block_weight,
            )
            if candidate is None:
                rejected.append(
                    {
                        "group_basis": basis,
                        "basis_value": str(basis_value),
                        "cargo_ids": sorted(cargo_set),
                        "reason": reason,
                    }
                )
            else:
                candidates.append(candidate.to_dict())

        return {
            "status": "ok",
            "errors": [],
            "warnings": (
                [f"{len(rejected)} candidate groups filtered"] if rejected else []
            ),
            "candidates": candidates,
            "rejected": rejected,
        }

    def _groups(self, cargo_df: pd.DataFrame) -> Iterable[tuple[str, Any, pd.DataFrame]]:
        if "order_id" in cargo_df:
            order_key = cargo_df["order_id"].fillna("").astype(str).str.strip()
            ordered = cargo_df.assign(_group_key=order_key)
            ordered = ordered[ordered["_group_key"] != ""]
            for (key, _cargo_class), group in ordered.groupby(
                ["_group_key", "cargo_class"], sort=True
            ):
                yield "same_order", key, group

        sized = cargo_df.assign(
            _group_key=cargo_df.apply(self._size_key, axis=1)
        )
        for (key, _cargo_class), group in sized.groupby(
            ["_group_key", "cargo_class"], sort=True
        ):
            yield "same_size", key, group

        if "category" in cargo_df:
            category_key = cargo_df["category"].fillna("").astype(str).str.strip().str.lower()
            typed = cargo_df.assign(_group_key=category_key)
            typed = typed[typed["_group_key"] != ""]
            for (key, _cargo_class), group in typed.groupby(
                ["_group_key", "cargo_class"], sort=True
            ):
                yield "same_type", key, group

    @staticmethod
    def _size_key(row: pd.Series) -> str:
        dims = (
            float(row["length_cm"]),
            float(row["width_cm"]),
            float(row["height_cm"]),
        )
        if _is_rotatable(row.get("can_rotate")):
            dims = tuple(sorted(dims))
        return "x".join(f"{value:.6f}" for value in dims)

    def _build_candidate(
        self,
        basis: str,
        basis_value: Any,
        group: pd.DataFrame,
        vehicle_limits: dict[str, float],
        max_block_weight: float,
    ) -> tuple[BlockCandidate | None, str]:
        cargo_class = str(group.iloc[0]["cargo_class"])
        if cargo_class not in {"F", "M"}:
            return None, "cargo_class_not_mergeable"

        total_weight = float(group["weight_kg"].sum())
        if total_weight > max_block_weight + 1e-6:
            return None, "block_overweight"

        layouts = [
            (
                "along_length",
                float(group["length_cm"].sum()),
                float(group["width_cm"].max()),
                float(group["height_cm"].max()),
            ),
            (
                "along_width",
                float(group["length_cm"].max()),
                float(group["width_cm"].sum()),
                float(group["height_cm"].max()),
            ),
        ]
        fitting = [
            layout
            for layout in layouts
            if layout[1] <= vehicle_limits["inner_length_cm"] + 1e-6
            and layout[2] <= vehicle_limits["inner_width_cm"] + 1e-6
            and layout[3] <= vehicle_limits["inner_height_cm"] + 1e-6
        ]
        if not fitting:
            return None, "block_exceeds_vehicle_dimensions"
        arrangement, length, width, height = min(
            fitting,
            key=lambda item: (item[1] * item[2] * item[3], item[1], item[2], item[0]),
        )

        cargo_ids = group["cargo_id"].astype(str).tolist()
        signature = f"{basis}|{'|'.join(sorted(cargo_ids))}"
        block_id = "BLK-" + hashlib.sha1(signature.encode("utf-8")).hexdigest()[:10]
        source_columns = [column for column in group.columns if not column.startswith("_")]
        cargo_items = [
            {key: _json_value(value) for key, value in row.items()}
            for row in group[source_columns].to_dict("records")
        ]
        if "category" in group:
            categories = [str(value or "unknown") for value in group["category"]]
        else:
            categories = ["unknown"] * len(group)
        volume = float(
            (
                group["length_cm"]
                * group["width_cm"]
                * group["height_cm"]
            ).sum()
        )
        return (
            BlockCandidate(
                block_id=block_id,
                cargo_ids=cargo_ids,
                cargo_items=cargo_items,
                total_length=length,
                total_width=width,
                total_height=height,
                total_weight=total_weight,
                volume=volume,
                category_summary=dict(sorted(Counter(categories).items())),
                constraints={
                    "group_basis": basis,
                    "basis_value": str(basis_value),
                    "cargo_class": cargo_class,
                    "floor_only": cargo_class == "F",
                    "protected_top": False,
                    "arrangement": arrangement,
                    "vertical_stack": False,
                },
            ),
            "",
        )
