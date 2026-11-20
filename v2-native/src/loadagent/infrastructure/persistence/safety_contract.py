"""Enterprise safety completeness gate layered above frozen R001-R014 semantics."""

from __future__ import annotations

import io
from typing import Any, Iterable

import pandas as pd

from .models import SafetyStatus


SAFETY_CONTRACT_VERSION = "loadagent-enterprise-safety-v1"

_FIELD_ALIASES = {
    "category": ("category", "cargo_category", "货物类别", "品类"),
    "shape": ("shape", "cargo_shape", "货物形状", "形状"),
    "hazardous_status": (
        "hazardous_status",
        "hazardous",
        "is_hazardous",
        "危险品状态",
        "是否危险品",
    ),
    "packaging_status": (
        "packaging_status",
        "package_status",
        "包装状态",
        "包装属性",
    ),
    "load_bearing_status": (
        "load_bearing_status",
        "bearing_status",
        "承压状态",
        "承压属性",
    ),
    "support_status": (
        "support_status",
        "支撑状态",
        "支撑属性",
    ),
    "fragile": ("fragile", "is_fragile", "易碎", "是否易碎"),
    "can_rotate": ("can_rotate", "rotatable", "is_rotatable", "可旋转", "是否可旋转"),
    "can_stack": ("can_stack", "stackable", "is_stackable", "可堆叠", "是否可堆叠"),
}

_CLASSIFICATION_VALUES = {
    "category": {
        "普通货物": "standard_solid",
        "标准箱装货物": "standard_solid",
        "standard_boxed_goods": "standard_solid",
        "general": "standard_solid",
        "solid": "standard_solid",
        "液体": "liquid",
        "liquid": "liquid",
        "危险品": "hazardous",
        "hazardous": "hazardous",
        "圆柱体": "nonstandard",
        "球体": "nonstandard",
        "不规则形状": "nonstandard",
        "长条状": "nonstandard",
        "锥形": "nonstandard",
    },
    "shape": {
        "长方体": "cuboid",
        "cuboid": "cuboid",
        "rectangular": "cuboid",
        "box": "cuboid",
        "圆柱体": "nonstandard",
        "球体": "nonstandard",
        "不规则形状": "nonstandard",
        "长条状": "nonstandard",
        "锥形": "nonstandard",
    },
}

_SAFETY_VALUES = {
    "hazardous_status": {
        "hazardous": "hazardous",
        "yes": "hazardous",
        "true": "hazardous",
        "1": "hazardous",
        "危险品": "hazardous",
        "是": "hazardous",
        "non_hazardous": "non_hazardous",
        "non-hazardous": "non_hazardous",
        "no": "non_hazardous",
        "false": "non_hazardous",
        "0": "non_hazardous",
        "非危险品": "non_hazardous",
        "否": "non_hazardous",
        "unknown": "unknown",
        "未知": "unknown",
    },
    "packaging_status": {
        "adequate": "adequate",
        "合格": "adequate",
        "适用": "adequate",
        "inadequate": "inadequate",
        "不合格": "inadequate",
        "不适用": "inadequate",
        "unknown": "unknown",
        "未知": "unknown",
    },
    "load_bearing_status": {
        "adequate": "adequate",
        "合格": "adequate",
        "满足": "adequate",
        "inadequate": "inadequate",
        "不合格": "inadequate",
        "不满足": "inadequate",
        "unknown": "unknown",
        "未知": "unknown",
    },
    "support_status": {
        "adequate": "adequate",
        "合格": "adequate",
        "满足": "adequate",
        "inadequate": "inadequate",
        "不合格": "inadequate",
        "不满足": "inadequate",
        "unknown": "unknown",
        "未知": "unknown",
    },
}

_BOOLEAN_VALUES = {
    "yes": "yes",
    "true": "yes",
    "1": "yes",
    "是": "yes",
    "允许": "yes",
    "no": "no",
    "false": "no",
    "0": "no",
    "否": "no",
    "不允许": "no",
    "unknown": "unknown",
    "未知": "unknown",
}

_RULE_PREREQUISITES = {
    "R004": {"can_rotate"},
    "R005": {"fragile", "can_stack"},
    "R010": {"support_status"},
    "R012": {"category"},
    "R013": {"category", "hazardous_status"},
    "R014": {"category", "shape"},
}

_PRECEDENCE = {
    SafetyStatus.OK.value: 0,
    SafetyStatus.WARN.value: 1,
    SafetyStatus.UNKNOWN.value: 2,
    SafetyStatus.BLOCK.value: 3,
}


def _read_csv(raw: bytes) -> pd.DataFrame:
    for encoding in ("utf-8-sig", "utf-8", "gbk"):
        try:
            return pd.read_csv(io.BytesIO(raw), encoding=encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("csv_encoding_unsupported")


def _column_key(value: object) -> str:
    return str(value or "").strip().lower().replace(" ", "").replace("_", "")


def _find_column(frame: pd.DataFrame, aliases: Iterable[str]) -> str | None:
    columns = {_column_key(column): str(column) for column in frame.columns}
    for alias in aliases:
        found = columns.get(_column_key(alias))
        if found is not None:
            return found
    return None


def _normalized_value(field: str, value: object) -> str | None:
    if pd.isna(value):
        return None
    text = str(value).strip().lower()
    if not text:
        return None
    if field in _SAFETY_VALUES:
        return _SAFETY_VALUES[field].get(text)
    if field in _CLASSIFICATION_VALUES:
        return _CLASSIFICATION_VALUES[field].get(text)
    return _BOOLEAN_VALUES.get(text)


def _issue(
    *,
    status: str,
    code: str,
    field: str,
    row_number: int | None = None,
    cargo_id: str | None = None,
) -> dict[str, Any]:
    return {
        "status": status,
        "code": code,
        "field": field,
        "row_number": row_number,
        "cargo_id": cargo_id,
    }


def _engine_rule_status(
    item: dict[str, Any],
    known_fields: set[str],
) -> str:
    raw = str(item.get("status") or "").strip().lower()
    if raw == "fail":
        return SafetyStatus.BLOCK.value
    if raw in {"warning", "warn", "info", "report_only"}:
        return SafetyStatus.WARN.value
    if raw in {"manual_review", "not_evaluated"}:
        return SafetyStatus.UNKNOWN.value
    if raw in {"pass", "not_applicable"}:
        prerequisites = _RULE_PREREQUISITES.get(str(item.get("rule_id")), set())
        return (
            SafetyStatus.OK.value
            if prerequisites.issubset(known_fields)
            else SafetyStatus.UNKNOWN.value
        )
    return SafetyStatus.UNKNOWN.value


def assess_safety_contract(
    cargo_bytes: bytes,
    engine_decision: dict[str, Any],
) -> dict[str, Any]:
    """Return a deterministic completeness and release gate without changing rules."""

    try:
        cargo = _read_csv(cargo_bytes)
    except (ValueError, pd.errors.ParserError, pd.errors.EmptyDataError):
        return {
            "contract_version": SAFETY_CONTRACT_VERSION,
            "status": SafetyStatus.UNKNOWN.value,
            "known_fields": [],
            "issues": [
                _issue(
                    status=SafetyStatus.UNKNOWN.value,
                    code="SAFETY_INPUT_UNREADABLE",
                    field="cargo",
                )
            ],
            "rule_statuses": [],
            "eligible_for_review": False,
            "release_allowed": False,
        }

    cargo_id_column = _find_column(cargo, ("cargo_id", "货物编号", "货号"))
    category_column = _find_column(
        cargo,
        ("category", "cargo_category", "货物类别", "品类"),
    )
    issues: list[dict[str, Any]] = []
    known_fields: set[str] = set()
    hazardous_rows: list[tuple[int, str | None]] = []

    for field, aliases in _FIELD_ALIASES.items():
        column = _find_column(cargo, aliases)
        if column is None:
            issues.append(
                _issue(
                    status=SafetyStatus.UNKNOWN.value,
                    code="SAFETY_FIELD_MISSING",
                    field=field,
                )
            )
            continue
        field_is_known = True
        for index, value in cargo[column].items():
            normalized = _normalized_value(field, value)
            cargo_id = (
                str(cargo.at[index, cargo_id_column]).strip()
                if cargo_id_column is not None
                else None
            )
            if normalized in {None, "unknown"}:
                field_is_known = False
                issues.append(
                    _issue(
                        status=SafetyStatus.UNKNOWN.value,
                        code="SAFETY_VALUE_UNKNOWN",
                        field=field,
                        row_number=int(index) + 2,
                        cargo_id=cargo_id,
                    )
                )
            elif normalized == "inadequate":
                issues.append(
                    _issue(
                        status=SafetyStatus.BLOCK.value,
                        code="SAFETY_VALUE_INADEQUATE",
                        field=field,
                        row_number=int(index) + 2,
                        cargo_id=cargo_id,
                    )
                )
            elif field == "hazardous_status" and normalized == "hazardous":
                hazardous_rows.append((int(index), cargo_id))
        if field_is_known:
            known_fields.add(field)

    for index, cargo_id in hazardous_rows:
        category = (
            str(cargo.at[index, category_column]).strip().lower()
            if category_column is not None and not pd.isna(cargo.at[index, category_column])
            else ""
        )
        if category not in {"危险品", "hazardous"}:
            issues.append(
                _issue(
                    status=SafetyStatus.UNKNOWN.value,
                    code="HAZARDOUS_CLASSIFICATION_NOT_PROPAGATED",
                    field="category",
                    row_number=index + 2,
                    cargo_id=cargo_id,
                )
            )

    if category_column is not None:
        hazardous_status_column = _find_column(
            cargo,
            _FIELD_ALIASES["hazardous_status"],
        )
        for index, value in cargo[category_column].items():
            category = _normalized_value("category", value)
            if category != "hazardous" or hazardous_status_column is None:
                continue
            status = _normalized_value(
                "hazardous_status",
                cargo.at[index, hazardous_status_column],
            )
            if status != "hazardous":
                issues.append(
                    _issue(
                        status=SafetyStatus.BLOCK.value,
                        code="HAZARDOUS_CLASSIFICATION_CONFLICT",
                        field="hazardous_status",
                        row_number=int(index) + 2,
                        cargo_id=(
                            str(cargo.at[index, cargo_id_column]).strip()
                            if cargo_id_column is not None
                            else None
                        ),
                    )
                )

    rule_statuses = []
    for item in engine_decision.get("rule_risk_report") or []:
        if not isinstance(item, dict):
            continue
        rule_statuses.append(
            {
                "rule_id": str(item.get("rule_id") or ""),
                "engine_status": str(item.get("status") or "not_evaluated"),
                "enterprise_status": _engine_rule_status(item, known_fields),
            }
        )

    statuses = [item["status"] for item in issues] + [
        item["enterprise_status"] for item in rule_statuses
    ]
    aggregate = max(
        statuses or [SafetyStatus.OK.value],
        key=lambda value: _PRECEDENCE[value],
    )
    engine_executable = bool(engine_decision.get("executable"))
    complete_engine_plan = (
        engine_executable
        and str(engine_decision.get("status")) == "complete_safe_plan"
        and not bool(engine_decision.get("unplaced_df"))
    )
    eligible = complete_engine_plan and aggregate in {
        SafetyStatus.OK.value,
        SafetyStatus.WARN.value,
    }
    release_allowed = complete_engine_plan and aggregate == SafetyStatus.OK.value
    return {
        "contract_version": SAFETY_CONTRACT_VERSION,
        "status": aggregate,
        "known_fields": sorted(known_fields),
        "issues": issues,
        "rule_statuses": rule_statuses,
        "eligible_for_review": eligible,
        "release_allowed": release_allowed,
    }
