"""Experimental evaluation adapter for candidate blocks and BlockSpaceSolver."""

from __future__ import annotations

import time
from typing import Any

import pandas as pd

from src.block_candidate_generator import BlockCandidateGenerator
from src.block_space_packing import BlockSpaceSolver
from src.cargo_classifier import CargoClassifier
from src.collision import boxes_collide
from src.rule_engine import _get_result_dims, run_all_checks
from src.scoring import score_candidate


VALID_SOLVER_MODES = {"single_cargo", "block_candidate"}


def _sequence(item: dict) -> int:
    value = item.get("unload_seq", item.get("destination_seq", 0))
    try:
        return int(float(value or 0))
    except (TypeError, ValueError):
        return 0


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if hasattr(value, "item"):
        return value.item()
    return str(value)


class BlockCandidateEvaluationAdapter:
    """Compare temporary candidate blocks with the unchanged single-cargo path."""

    def __init__(self, solver=None, generator=None):
        self.solver = solver or BlockSpaceSolver()
        self.generator = generator or BlockCandidateGenerator()

    def prepare_input(
        self,
        cargo_df: pd.DataFrame,
        vehicle_row: dict,
        config: dict | None = None,
    ) -> dict:
        config = dict(config or {})
        generated = self.generator.generate(cargo_df, vehicle_row, config)
        if generated.get("status") != "ok":
            return {
                "status": "blocked",
                "errors": list(generated.get("errors") or ["block_generation_failed"]),
                "warnings": list(generated.get("warnings") or []),
                "solver_input": cargo_df.copy(),
                "solver_config": config,
                "selected_blocks": [],
                "block_map": {},
                "generation": generated,
            }

        selected_blocks = []
        used_cargo_ids: set[str] = set()
        adapter_warnings = []
        for candidate in generated.get("candidates", []):
            cargo_ids = {str(item) for item in candidate.get("cargo_ids", [])}
            if not cargo_ids or cargo_ids & used_cargo_ids:
                continue
            sequences = {_sequence(item) for item in candidate.get("cargo_items", [])}
            if len(sequences) > 1:
                adapter_warnings.append(
                    f"{candidate.get('block_id', '')}: mixed unload sequence skipped"
                )
                continue
            selected_blocks.append(candidate)
            used_cargo_ids.update(cargo_ids)

        threshold = float(config.get("heavy_threshold_kg", 200))
        classified = CargoClassifier(threshold).classify(cargo_df)
        remaining = classified[
            ~classified["cargo_id"].astype(str).isin(used_cargo_ids)
        ].copy()
        if not remaining.empty:
            remaining.loc[remaining["cargo_class"] == "F", "category"] = "heavy"

        block_rows = []
        for candidate in selected_blocks:
            cargo_class = str(candidate.get("constraints", {}).get("cargo_class", "M"))
            sequence_values = [_sequence(item) for item in candidate.get("cargo_items", [])]
            block_rows.append(
                {
                    "cargo_id": candidate["block_id"],
                    "order_id": candidate["block_id"],
                    "length_cm": candidate["total_length"],
                    "width_cm": candidate["total_width"],
                    "height_cm": candidate["total_height"],
                    "weight_kg": candidate["total_weight"],
                    "category": "heavy" if cargo_class == "F" else "general",
                    "fragile": "no",
                    "can_stack": "yes",
                    "can_rotate": "no",
                    "unload_seq": sequence_values[0] if sequence_values else 0,
                    "cargo_class": cargo_class,
                }
            )

        parts = []
        if block_rows:
            parts.append(pd.DataFrame(block_rows))
        if not remaining.empty:
            parts.append(remaining)
        solver_input = pd.concat(parts, ignore_index=True, sort=False) if parts else classified.head(0)
        max_input_weight = pd.to_numeric(
            solver_input.get("weight_kg", pd.Series(dtype=float)), errors="coerce"
        ).fillna(0).max()
        solver_config = dict(config)
        solver_config["heavy_threshold_kg"] = max(threshold, float(max_input_weight) + 1.0)

        return {
            "status": "ok",
            "errors": [],
            "warnings": list(generated.get("warnings") or []) + adapter_warnings,
            "solver_input": solver_input,
            "solver_config": solver_config,
            "selected_blocks": selected_blocks,
            "block_map": {item["block_id"]: item for item in selected_blocks},
            "generation": generated,
        }

    def evaluate(
        self,
        cargo_df: pd.DataFrame,
        vehicle_row: dict,
        solver_mode: str = "single_cargo",
        config: dict | None = None,
    ) -> dict:
        config = dict(config or {})
        baseline_raw = self.solver.solve(cargo_df, vehicle_row, config)
        baseline = self._assess(baseline_raw, cargo_df, vehicle_row, config)
        if solver_mode == "single_cargo":
            return self._with_experiment(
                baseline,
                selected_mode="single_cargo",
                fallback_used=False,
                fallback_reason="",
                diagnostics=self._build_diagnostics(
                    None, baseline, None, None, cargo_df
                ),
            )
        if solver_mode not in VALID_SOLVER_MODES:
            return self._with_experiment(
                baseline,
                selected_mode="single_cargo",
                fallback_used=True,
                fallback_reason=f"unsupported_solver_mode: {solver_mode}",
                diagnostics=self._build_diagnostics(
                    None, baseline, None, None, cargo_df
                ),
            )

        started = time.perf_counter()
        prepared = None
        block_raw = None
        try:
            prepared = self.prepare_input(cargo_df, vehicle_row, config)
            if prepared["status"] != "ok":
                reason = prepared["errors"][0] if prepared["errors"] else "block_generation_failed"
                return self._with_experiment(
                    baseline,
                    "single_cargo",
                    True,
                    reason,
                    prepared=prepared,
                    diagnostics=self._build_diagnostics(
                        prepared, baseline, None, None, cargo_df
                    ),
                )
            if not prepared["selected_blocks"]:
                return self._with_experiment(
                    baseline,
                    "single_cargo",
                    True,
                    "no_compatible_candidate_blocks",
                    prepared=prepared,
                    diagnostics=self._build_diagnostics(
                        prepared, baseline, None, None, cargo_df
                    ),
                )
            block_raw = self.solver.solve(
                prepared["solver_input"], vehicle_row, prepared["solver_config"]
            )
            if block_raw.get("status") in {"failed", "blocked"}:
                return self._with_experiment(
                    baseline,
                    "single_cargo",
                    True,
                    f"block_solver_{block_raw.get('status')}",
                    prepared=prepared,
                    diagnostics=self._build_diagnostics(
                        prepared, baseline, None, block_raw, cargo_df
                    ),
                )
            expanded = self.expand_result(
                block_raw, prepared, cargo_df, vehicle_row
            )
            expanded["metrics"]["elapsed_ms"] = round(
                (time.perf_counter() - started) * 1000
            )
            block_result = self._assess(expanded, cargo_df, vehicle_row, config)
        except Exception as exc:
            return self._with_experiment(
                baseline,
                "single_cargo",
                True,
                f"block_candidate_failed: {exc}",
                prepared=prepared,
                diagnostics=self._build_diagnostics(
                    prepared, baseline, None, block_raw, cargo_df
                ),
            )

        block_score = block_result["commercial_score"]
        baseline_score = baseline["commercial_score"]
        diagnostics = self._build_diagnostics(
            prepared, baseline, block_result, block_raw, cargo_df
        )
        if block_score["fail_count"]:
            return self._with_experiment(
                baseline,
                "single_cargo",
                True,
                "block_candidate_hard_rule_fail",
                prepared=prepared,
                block_result=block_result,
                diagnostics=diagnostics,
            )
        if block_score["sort_key"] <= baseline_score["sort_key"]:
            return self._with_experiment(
                baseline,
                "single_cargo",
                True,
                "block_candidate_not_commercially_better",
                prepared=prepared,
                block_result=block_result,
                diagnostics=diagnostics,
            )
        return self._with_experiment(
            block_result,
            "block_candidate",
            False,
            "",
            prepared=prepared,
            block_result=block_result,
            baseline=baseline,
            diagnostics=diagnostics,
        )

    def expand_result(
        self,
        raw_result: dict,
        prepared: dict,
        cargo_df: pd.DataFrame,
        vehicle_row: dict,
    ) -> dict:
        block_map = prepared.get("block_map", {})
        expanded_result = []
        for placement in raw_result.get("result", []):
            cargo_id = str(placement.get("cargo_id", ""))
            candidate = block_map.get(cargo_id)
            if candidate is None:
                expanded_result.append(dict(placement))
                continue
            if int(placement.get("orientation", 0) or 0) != 0:
                raise ValueError(f"temporary block rotated: {cargo_id}")
            cursor = 0.0
            arrangement = candidate.get("constraints", {}).get("arrangement")
            for item in candidate.get("cargo_items", []):
                dx = float(item.get("length_cm", 0) or 0)
                dy = float(item.get("width_cm", 0) or 0)
                dz = float(item.get("height_cm", 0) or 0)
                row = dict(placement)
                row.update(
                    {
                        "cargo_id": str(item.get("cargo_id", "")),
                        "x": float(placement.get("x", 0)) + (cursor if arrangement == "along_length" else 0),
                        "y": float(placement.get("y", 0)) + (cursor if arrangement == "along_width" else 0),
                        "z": float(placement.get("z", 0)),
                        "orientation": 0,
                        "dim_x": dx,
                        "dim_y": dy,
                        "dim_z": dz,
                    }
                )
                expanded_result.append(row)
                cursor += dx if arrangement == "along_length" else dy

        expanded_unplaced = []
        for item in raw_result.get("unplaced", []):
            cargo_id = str(item.get("cargo_id", ""))
            candidate = block_map.get(cargo_id)
            if candidate is None:
                expanded_unplaced.append(dict(item))
                continue
            for source in candidate.get("cargo_items", []):
                expanded_unplaced.append(
                    {
                        "cargo_id": str(source.get("cargo_id", "")),
                        "unplaced_reason": "block_candidate_unplaced",
                    }
                )

        for index, item in enumerate(expanded_result, start=1):
            item["load_seq"] = index
        expected_ids = cargo_df["cargo_id"].astype(str).tolist()
        observed_ids = [str(item.get("cargo_id", "")) for item in expanded_result]
        observed_ids.extend(str(item.get("cargo_id", "")) for item in expanded_unplaced)
        if sorted(observed_ids) != sorted(expected_ids) or len(observed_ids) != len(set(observed_ids)):
            raise ValueError("expanded cargo coverage mismatch")

        temporary_ids = sorted(
            cargo_id for cargo_id in observed_ids if cargo_id in block_map
        )
        floor_cargo_ids = {
            str(cargo_id)
            for candidate in block_map.values()
            if candidate.get("constraints", {}).get("floor_only")
            for cargo_id in candidate.get("cargo_ids", [])
        }
        floor_only_valid = all(
            float(item.get("z", 0)) <= 0.001
            for item in expanded_result
            if str(item.get("cargo_id", "")) in floor_cargo_ids
        )
        within_vehicle = all(
            float(item.get("x", 0)) + float(item.get("dim_x", 0))
            <= float(vehicle_row.get("inner_length_cm", 0)) + 1e-6
            and float(item.get("y", 0)) + float(item.get("dim_y", 0))
            <= float(vehicle_row.get("inner_width_cm", 0)) + 1e-6
            and float(item.get("z", 0)) + float(item.get("dim_z", 0))
            <= float(vehicle_row.get("inner_height_cm", 0)) + 1e-6
            for item in expanded_result
        )
        expansion_validation = {
            "valid": not temporary_ids and floor_only_valid and within_vehicle,
            "expected_count": len(expected_ids),
            "observed_count": len(observed_ids),
            "observed_cargo_ids": observed_ids,
            "temporary_block_ids_remaining": temporary_ids,
            "floor_only_valid": floor_only_valid,
            "within_vehicle_bounds": within_vehicle,
        }

        metrics = self._expanded_metrics(
            expanded_result, cargo_df, vehicle_row, raw_result.get("metrics", {})
        )
        return {
            "status": "ok",
            "result": expanded_result,
            "unplaced": expanded_unplaced,
            "metrics": metrics,
            "message": raw_result.get("message", ""),
            "expansion_validation": expansion_validation,
        }

    def _assess(
        self,
        raw_result: dict,
        cargo_df: pd.DataFrame,
        vehicle_row: dict,
        config: dict,
    ) -> dict:
        result = [dict(item) for item in raw_result.get("result", [])]
        unplaced = [dict(item) for item in raw_result.get("unplaced", [])]
        metrics = dict(raw_result.get("metrics", {}))
        metrics.setdefault("vehicle_count", 1)
        rules_enabled = config.get("rules_enabled") or config.get("rules", {}).get("enabled")
        post_check = run_all_checks(
            cargo_df,
            pd.DataFrame([vehicle_row]),
            pd.DataFrame(result),
            enabled=rules_enabled,
        )
        candidate = {
            "result": result,
            "unplaced": unplaced,
            "metrics": metrics,
            "post_check": post_check,
        }
        commercial_score = score_candidate(candidate)
        status = "ok"
        if commercial_score["warn_count"] or commercial_score["review_count"]:
            status = "needs_review"
        if unplaced and status == "ok":
            status = "partial"
        if commercial_score["fail_count"]:
            status = "blocked"
        return {
            "status": status,
            "result": result,
            "unplaced": unplaced,
            "metrics": metrics,
            "message": raw_result.get("message", ""),
            "post_check": post_check,
            "commercial_score": commercial_score,
            "expansion_validation": raw_result.get("expansion_validation", {}),
        }

    def _build_diagnostics(
        self,
        prepared: dict | None,
        baseline: dict,
        block_result: dict | None,
        block_raw: dict | None,
        cargo_df: pd.DataFrame,
    ) -> dict:
        prepared = prepared or {}
        generation = prepared.get("generation") or {}
        selected_blocks = list(prepared.get("selected_blocks") or [])
        cargo_to_block = {
            str(cargo_id): str(candidate.get("block_id", ""))
            for candidate in selected_blocks
            for cargo_id in candidate.get("cargo_ids", [])
        }
        fill = self._block_fill_ratio(selected_blocks)
        triggered = self._triggered_rule_audit(
            block_result, cargo_df, cargo_to_block
        )
        baseline_triggered = self._triggered_rule_audit(
            baseline, cargo_df, {}
        )
        rejected = [
            {
                "group_basis": item.get("group_basis", ""),
                "cargo_ids": list(item.get("cargo_ids", [])),
                "reason": item.get("reason", ""),
            }
            for item in generation.get("rejected", [])
        ]
        return _json_safe(
            {
                "generator_candidate_count": len(generation.get("candidates", [])),
                "selected_block_ids": [
                    str(item.get("block_id", "")) for item in selected_blocks
                ],
                "covered_cargo_ids": sorted(cargo_to_block),
                "rejected_block_reasons": rejected,
                "block_raw_metrics": dict((block_raw or {}).get("metrics", {})),
                "baseline_metrics": dict(baseline.get("metrics", {})),
                "triggered_rules": triggered,
                "baseline_triggered_rules": baseline_triggered,
                "expansion_validation": dict(
                    (block_result or {}).get("expansion_validation", {})
                ),
                "block_fill_ratio": fill,
                "first_divergence": self._first_divergence(
                    baseline, block_result
                ),
            }
        )

    @staticmethod
    def _block_fill_ratio(selected_blocks: list[dict]) -> dict:
        rows = []
        total_box = 0.0
        total_cargo = 0.0
        for candidate in selected_blocks:
            box_volume = (
                float(candidate.get("total_length", 0))
                * float(candidate.get("total_width", 0))
                * float(candidate.get("total_height", 0))
            )
            cargo_volume = float(candidate.get("volume", 0) or 0)
            fill_ratio = cargo_volume / box_volume if box_volume else 0.0
            rows.append(
                {
                    "block_id": str(candidate.get("block_id", "")),
                    "cargo_ids": list(candidate.get("cargo_ids", [])),
                    "bounding_box_volume": box_volume,
                    "cargo_volume": cargo_volume,
                    "fill_ratio": round(fill_ratio, 6),
                    "gap_ratio": round(1.0 - fill_ratio, 6),
                }
            )
            total_box += box_volume
            total_cargo += cargo_volume
        overall = total_cargo / total_box if total_box else 0.0
        return {
            "overall": round(overall, 6),
            "gap_ratio": round(1.0 - overall, 6) if total_box else 0.0,
            "blocks": rows,
        }

    def _triggered_rule_audit(
        self,
        result: dict | None,
        cargo_df: pd.DataFrame,
        cargo_to_block: dict[str, str],
    ) -> list[dict]:
        if not result:
            return []
        result_by_id = {
            str(item.get("cargo_id", "")): item
            for item in result.get("result", [])
        }
        cargo_by_id = {
            str(item.get("cargo_id", "")): item
            for item in cargo_df.to_dict("records")
        }
        audited = []
        for rule in result.get("post_check", []):
            if rule.get("status") != "fail":
                continue
            violations = []
            for violation in rule.get("violations", []):
                raw_ids = str(violation.get("cargo_id", ""))
                cargo_ids = [item.strip() for item in raw_ids.split("&") if item.strip()]
                geometry = []
                for cargo_id in cargo_ids:
                    placed = result_by_id.get(cargo_id)
                    source = cargo_by_id.get(cargo_id)
                    if placed is None or source is None:
                        continue
                    rule_dims = _get_result_dims(placed, source)
                    geometry.append(
                        {
                            "cargo_id": cargo_id,
                            "block_id": cargo_to_block.get(cargo_id, ""),
                            "position": [
                                float(placed.get("x", 0)),
                                float(placed.get("y", 0)),
                                float(placed.get("z", 0)),
                            ],
                            "orientation": placed.get("orientation", 0),
                            "solver_dims": [
                                float(placed.get("dim_x", 0)),
                                float(placed.get("dim_y", 0)),
                                float(placed.get("dim_z", 0)),
                            ],
                            "rule_dims": [
                                rule_dims["dim_x"],
                                rule_dims["dim_y"],
                                rule_dims["dim_z"],
                            ],
                        }
                    )
                actual_collision = None
                if rule.get("rule_id") == "R003" and len(geometry) == 2:
                    left = result_by_id[geometry[0]["cargo_id"]]
                    right = result_by_id[geometry[1]["cargo_id"]]
                    actual_collision = boxes_collide(
                        {axis: float(left.get(axis, 0)) for axis in ("x", "y", "z")},
                        {
                            f"dim_{axis}": float(left.get(f"dim_{axis}", 0))
                            for axis in ("x", "y", "z")
                        },
                        {axis: float(right.get(axis, 0)) for axis in ("x", "y", "z")},
                        {
                            f"dim_{axis}": float(right.get(f"dim_{axis}", 0))
                            for axis in ("x", "y", "z")
                        },
                    )
                block_ids = sorted(
                    {
                        cargo_to_block.get(cargo_id, "")
                        for cargo_id in cargo_ids
                        if cargo_to_block.get(cargo_id, "")
                    }
                )
                if rule.get("rule_id") == "R003" and actual_collision is False:
                    introduced_stage = "rule_interpretation"
                elif len(block_ids) == 1 and block_ids:
                    introduced_stage = "expansion"
                else:
                    introduced_stage = "solver"
                violations.append(
                    {
                        "cargo_ids": cargo_ids,
                        "block_ids": block_ids,
                        "vehicle_id": violation.get("vehicle_id", ""),
                        "problem": violation.get("problem", ""),
                        "suggestion": violation.get("suggestion", ""),
                        "introduced_stage": introduced_stage,
                        "actual_collision": actual_collision,
                        "geometry": geometry,
                    }
                )
            audited.append(
                {
                    "rule_id": rule.get("rule_id", ""),
                    "status": rule.get("status", ""),
                    "violations": violations,
                }
            )
        return audited

    @staticmethod
    def _first_divergence(
        baseline: dict,
        block_result: dict | None,
    ) -> dict:
        if not block_result:
            return {}
        baseline_rows = baseline.get("result", [])
        block_rows = block_result.get("result", [])
        fields = ("cargo_id", "x", "y", "z", "dim_x", "dim_y", "dim_z", "orientation")
        for index in range(max(len(baseline_rows), len(block_rows))):
            left = baseline_rows[index] if index < len(baseline_rows) else None
            right = block_rows[index] if index < len(block_rows) else None
            left_values = [left.get(field) for field in fields] if left else None
            right_values = [right.get(field) for field in fields] if right else None
            if left_values != right_values:
                same_cargo = bool(
                    left
                    and right
                    and str(left.get("cargo_id", ""))
                    == str(right.get("cargo_id", ""))
                )
                return {
                    "index": index,
                    "reason": (
                        "placement_geometry_changed"
                        if same_cargo
                        else "placement_sequence_changed"
                    ),
                    "cargo_id": str((right or left or {}).get("cargo_id", "")),
                    "baseline": left,
                    "block_candidate": right,
                }
        baseline_unplaced = [item.get("cargo_id") for item in baseline.get("unplaced", [])]
        block_unplaced = [item.get("cargo_id") for item in block_result.get("unplaced", [])]
        if baseline_unplaced != block_unplaced:
            return {
                "index": min(len(baseline_rows), len(block_rows)),
                "reason": "unplaced_set_changed",
                "baseline_unplaced": baseline_unplaced,
                "block_unplaced": block_unplaced,
            }
        return {}

    def _expanded_metrics(
        self,
        result: list[dict],
        cargo_df: pd.DataFrame,
        vehicle_row: dict,
        raw_metrics: dict,
    ) -> dict:
        vehicle_volume = (
            float(vehicle_row.get("inner_length_cm", 0))
            * float(vehicle_row.get("inner_width_cm", 0))
            * float(vehicle_row.get("inner_height_cm", 0))
        )
        used_volume = sum(
            float(item.get("dim_x", 0))
            * float(item.get("dim_y", 0))
            * float(item.get("dim_z", 0))
            for item in result
        )
        placed_ids = {str(item.get("cargo_id", "")) for item in result}
        placed_weight = pd.to_numeric(
            cargo_df[cargo_df["cargo_id"].astype(str).isin(placed_ids)]["weight_kg"],
            errors="coerce",
        ).fillna(0).sum()
        metrics = dict(raw_metrics)
        metrics.update(
            {
                "solver": "block_space",
                "vehicle_count": 1,
                "volume_utilization": round(used_volume / vehicle_volume, 4) if vehicle_volume else 0.0,
                "weight_utilization": round(
                    float(placed_weight) / float(vehicle_row.get("max_weight_kg", 1)), 4
                ),
                "item_count_placed": len(result),
                "item_count_total": len(cargo_df),
                "unload_inversion_count": self._count_unload_inversions(result, cargo_df),
            }
        )
        return metrics

    @staticmethod
    def _count_unload_inversions(result: list[dict], cargo_df: pd.DataFrame) -> int:
        sequence_by_id = {
            str(row.get("cargo_id", "")): _sequence(row)
            for row in cargo_df.to_dict("records")
        }
        count = 0
        for index, left in enumerate(result):
            for right in result[index + 1 :]:
                left_seq = sequence_by_id.get(str(left.get("cargo_id", "")), 0)
                right_seq = sequence_by_id.get(str(right.get("cargo_id", "")), 0)
                left_x = float(left.get("x", 0))
                right_x = float(right.get("x", 0))
                if left_seq < right_seq and left_x > right_x + 1e-6:
                    count += 1
                elif right_seq < left_seq and right_x > left_x + 1e-6:
                    count += 1
        return count

    @staticmethod
    def _with_experiment(
        result: dict,
        selected_mode: str,
        fallback_used: bool,
        fallback_reason: str,
        prepared: dict | None = None,
        block_result: dict | None = None,
        baseline: dict | None = None,
        diagnostics: dict | None = None,
    ) -> dict:
        output = dict(result)
        output["metrics"] = dict(result.get("metrics", {}))
        output["metrics"]["solver_mode"] = selected_mode
        experiment = {
            "selected_mode": selected_mode,
            "fallback_used": fallback_used,
            "fallback_reason": fallback_reason,
            "candidate_count": len((prepared or {}).get("selected_blocks", [])),
            "selected_block_ids": [
                item.get("block_id", "") for item in (prepared or {}).get("selected_blocks", [])
            ],
            "baseline_score": (baseline or result).get("commercial_score", {}).get("sort_key"),
            "block_candidate_score": (block_result or {}).get("commercial_score", {}).get("sort_key"),
        }
        experiment.update(diagnostics or {})
        output["experiment"] = _json_safe(experiment)
        return output
