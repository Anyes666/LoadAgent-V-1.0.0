"""Vehicle ordering strategies for LoadAgent."""

from __future__ import annotations

import pandas as pd


def _numeric_column(df: pd.DataFrame, column: str) -> pd.Series:
    if column not in df:
        return pd.Series(0.0, index=df.index, dtype="float64")
    return pd.to_numeric(df[column], errors="coerce").fillna(0)


def _vehicle_volume_cm3(df: pd.DataFrame) -> pd.Series:
    return (
        _numeric_column(df, "inner_length_cm")
        * _numeric_column(df, "inner_width_cm")
        * _numeric_column(df, "inner_height_cm")
    )


def _cargo_totals(cargo_df: pd.DataFrame | None) -> tuple[float, float]:
    if cargo_df is None or len(cargo_df) == 0:
        return 0.0, 0.0
    volume = (
        pd.to_numeric(cargo_df.get("length_cm", 0), errors="coerce").fillna(0)
        * pd.to_numeric(cargo_df.get("width_cm", 0), errors="coerce").fillna(0)
        * pd.to_numeric(cargo_df.get("height_cm", 0), errors="coerce").fillna(0)
    ).sum()
    weight = pd.to_numeric(cargo_df.get("weight_kg", 0), errors="coerce").fillna(0).sum()
    return float(volume), float(weight)


def order_vehicles(
    vehicle_df: pd.DataFrame,
    strategy: str = "large_first",
    cargo_df: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Return vehicles ordered by the selected deterministic strategy."""
    result = vehicle_df.copy()
    result["_volume_cm3"] = _vehicle_volume_cm3(result)
    result["_max_weight_kg"] = pd.to_numeric(
        result.get("max_weight_kg", 0), errors="coerce"
    ).fillna(0)

    if strategy == "greedy_sequential":
        ordered = result
    elif strategy == "min_feasible_first":
        # 从最小可行车开始试：体积/载重升序。
        # 配合 planner 的"全装下即停"，第一辆能装下全部货物的车即装载率最优解。
        ordered = result.sort_values(by=["_volume_cm3", "_max_weight_kg"], ascending=[True, True])
    elif strategy == "small_first":
        ordered = result.sort_values(by=["_volume_cm3", "_max_weight_kg"], ascending=[True, True])
    elif strategy == "large_first":
        ordered = result.sort_values(by=["_volume_cm3", "_max_weight_kg"], ascending=[False, False])
    elif strategy == "density_balance":
        cargo_volume, cargo_weight = _cargo_totals(cargo_df)
        if cargo_volume <= 0 or cargo_weight <= 0:
            ordered = result.sort_values(
                by=["_volume_cm3", "_max_weight_kg"], ascending=[False, False]
            )
        else:
            target_ratio = (cargo_volume / 1_000_000) / max(cargo_weight / 1000, 0.01)
            result["_ratio"] = (result["_volume_cm3"] / 1_000_000) / (
                result["_max_weight_kg"].clip(lower=0.01) / 1000
            )
            result["_covers_load"] = (
                (result["_volume_cm3"] >= cargo_volume) & (result["_max_weight_kg"] >= cargo_weight)
            ).astype(int)
            result["_ratio_delta"] = (result["_ratio"] - target_ratio).abs()
            ordered = result.sort_values(
                by=["_covers_load", "_ratio_delta", "_volume_cm3"],
                ascending=[False, True, True],
            )
    elif strategy == "cost_capacity_balance":
        cargo_volume, cargo_weight = _cargo_totals(cargo_df)
        costs = (
            pd.to_numeric(result["fixed_cost"], errors="coerce")
            if "fixed_cost" in result
            else pd.Series(float("nan"), index=result.index, dtype="float64")
        )
        if cargo_volume <= 0 or cargo_weight <= 0 or costs.isna().any() or (costs < 0).any():
            ordered = result.sort_values(
                by=["_volume_cm3", "_max_weight_kg"], ascending=[False, False]
            )
        else:
            result["_fixed_cost"] = costs
            result["_capacity_coverage"] = (
                result["_volume_cm3"] / cargo_volume + result["_max_weight_kg"] / cargo_weight
            )
            result["_cost_capacity_score"] = result["_fixed_cost"] / result[
                "_capacity_coverage"
            ].clip(lower=1e-12)
            ordered = result.sort_values(
                by=["_cost_capacity_score", "_fixed_cost", "_volume_cm3"],
                ascending=[True, True, False],
                kind="stable",
            )
    else:
        raise ValueError(
            "unknown vehicle strategy: "
            f"{strategy}. valid: greedy_sequential, min_feasible_first, small_first, "
            "large_first, density_balance, cost_capacity_balance"
        )

    return ordered.drop(
        columns=[
            "_volume_cm3",
            "_max_weight_kg",
            "_ratio",
            "_covers_load",
            "_ratio_delta",
            "_fixed_cost",
            "_capacity_coverage",
            "_cost_capacity_score",
        ],
        errors="ignore",
    ).reset_index(drop=True)
