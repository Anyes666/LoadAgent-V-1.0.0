# -*- coding: utf-8 -*-
"""Phase 5.2A 车辆数据合同。

本模块只处理调用方传入的数据，不读取配置、环境变量或固定路径文件。
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import unicodedata
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd


CONTRACT_VERSION = "phase5.2a-v1"
SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")
SHANGHAI_OFFSET = timedelta(hours=8)

SOURCE_FIELDS = (
    "vehicle_id",
    "vehicle_type",
    "inner_length_cm",
    "inner_width_cm",
    "inner_height_cm",
    "max_weight_kg",
    "notes",
)
NUMERIC_SOURCE_FIELDS = {
    "inner_length_cm",
    "inner_width_cm",
    "inner_height_cm",
    "max_weight_kg",
}
CAPACITY_FIELDS = (
    "inner_length_cm",
    "inner_width_cm",
    "inner_height_cm",
    "max_weight_kg",
)
SNAPSHOT_REQUIRED_FIELDS = (
    "snapshot_version",
    "observed_at",
    "service_date",
    "vehicle_id",
    "vehicle_type_id",
    "availability_status",
    "available_from",
    "available_until",
    "expected_arrival_time",
    "quote_expire_time",
    "location",
    "route_tags",
    "license_tags",
    "reservation_status",
    "pricing_mode",
    "all_in_quote",
)
BLOCKING_ANOMALIES = {
    "invalid_capacity_value",
    "duplicate_vehicle_type_id",
    "missing_vehicle_type_id",
    "invalid_verification_interval",
}


def _envelope(*, data: Any = None, row_count: int = 0) -> dict:
    return {
        "status": "ok",
        "errors": [],
        "warnings": [],
        "blocking_codes": [],
        "row_count": int(row_count),
        "valid_row_count": 0,
        "rejected_rows": [],
        "quality_metrics": {},
        "audit_records": [],
        "contract_version": CONTRACT_VERSION,
        "data": data,
    }


def _block(result: dict, code: str, message: str | None = None) -> None:
    result["status"] = "blocked"
    if code not in result["blocking_codes"]:
        result["blocking_codes"].append(code)
    text = message or code
    if text not in result["errors"]:
        result["errors"].append(text)


def _normalize_text(value: Any) -> str:
    if value is None:
        return ""
    return unicodedata.normalize("NFC", str(value).strip())


def _canonical_decimal(value: Any) -> str:
    text = _normalize_text(value)
    if text == "":
        return ""
    try:
        number = Decimal(text)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"invalid decimal: {text}") from exc
    if not number.is_finite():
        raise ValueError(f"non-finite decimal: {text}")
    rendered = format(number, "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    if rendered in {"", "-0"}:
        rendered = "0"
    return rendered


def canonical_source_record_hash(record: dict) -> str:
    """对原始七字段的规范化表示计算 SHA-256。"""
    canonical = {}
    for field in SOURCE_FIELDS:
        value = record.get(field, "")
        canonical[field] = (
            _canonical_decimal(value)
            if field in NUMERIC_SOURCE_FIELDS
            else _normalize_text(value)
        )
    payload = json.dumps(
        canonical,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def parse_shanghai_datetime(value: Any) -> tuple[datetime | None, str | None]:
    """解析 RFC 3339 +08:00 时间并统一为 Asia/Shanghai。"""
    if value is None or _normalize_text(value) == "":
        return None, None
    try:
        parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None, "invalid_timezone"
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None, "naive_datetime_not_allowed"
    if parsed.utcoffset() != SHANGHAI_OFFSET:
        return None, "invalid_timezone"
    return parsed.astimezone(SHANGHAI_TZ), None


def _normalize_as_of(as_of: datetime) -> tuple[datetime | None, str | None]:
    return parse_shanghai_datetime(as_of)


def _extract_nominal_length(vehicle_type: Any) -> float | None:
    match = re.search(r"([0-9]+(?:\.[0-9]+)?)m", _normalize_text(vehicle_type))
    return float(match.group(1)) if match else None


def _vehicle_group(nominal: float | None) -> str:
    if nominal is None or math.isnan(nominal):
        return "other"
    if nominal == 4.2:
        return "4.2m"
    if nominal in {4.8, 5.2, 5.5}:
        return "5m"
    if nominal == 6.8:
        return "6.8m"
    if nominal == 9.6:
        return "9.6m"
    return f"{nominal:g}m"


def _codes(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    return [item.strip() for item in str(value).split(";") if item.strip()]


def _positive_capacity(row: dict) -> bool:
    for field in CAPACITY_FIELDS:
        try:
            value = Decimal(_normalize_text(row.get(field, "")))
        except (InvalidOperation, ValueError):
            return False
        if not value.is_finite() or value <= 0:
            return False
    return True


def _valid_interval(row: dict, expected_level: str, as_of: datetime) -> tuple[bool, list[str]]:
    if _normalize_text(row.get("verification_level")) != expected_level:
        return False, []
    start, start_error = parse_shanghai_datetime(row.get("verified_at"))
    end, end_error = parse_shanghai_datetime(row.get("valid_until"))
    errors = [code for code in (start_error, end_error) if code]
    if errors or start is None or end is None:
        return False, errors
    if start > end:
        return False, ["invalid_temporal_order"]
    if not (start <= as_of <= end):
        return False, []
    row_codes = set(_codes(row.get("anomaly_codes")))
    has_blocking = bool(row.get("has_blocking_anomaly")) or bool(row_codes & BLOCKING_ANOMALIES)
    if has_blocking or not _positive_capacity(row):
        return False, []
    return True, []


def _dispatch_eligible(row: dict, as_of: datetime) -> tuple[bool, list[str]]:
    return _valid_interval(row, "type_verified", as_of)


def audit_vehicle_type_master(
    type_df: pd.DataFrame,
    *,
    as_of: datetime,
    source_file_name: str,
) -> dict:
    """审计并派生车型主数据，不修改输入 DataFrame。"""
    result = _envelope(row_count=len(type_df))
    normalized_as_of, as_of_error = _normalize_as_of(as_of)
    if as_of_error or normalized_as_of is None:
        _block(result, as_of_error or "invalid_timezone")
        return result

    missing = [field for field in SOURCE_FIELDS if field not in type_df.columns]
    if missing:
        _block(result, "missing_required_fields", ",".join(missing))
        return result

    output_rows = []
    audit_records = []
    rejected_rows = []
    ids = type_df["vehicle_id"].astype("string").fillna("").str.strip()
    duplicate_ids = set(ids[ids.duplicated(keep=False)].tolist())

    for offset, (_, raw_series) in enumerate(type_df.iterrows(), start=2):
        raw = raw_series.to_dict()
        row = {field: _normalize_text(raw.get(field, "")) for field in SOURCE_FIELDS}
        row.update({
            key: raw.get(key)
            for key in ("verification_level", "verified_at", "valid_until", "anomaly_codes")
            if key in raw
        })
        vehicle_type_id = row["vehicle_id"]
        anomaly_codes = _codes(row.get("anomaly_codes"))
        blocking_codes = []

        if not vehicle_type_id:
            anomaly_codes.append("missing_vehicle_type_id")
            blocking_codes.append("missing_vehicle_type_id")
        if vehicle_type_id in duplicate_ids:
            anomaly_codes.append("duplicate_vehicle_type_id")
            blocking_codes.append("duplicate_vehicle_type_id")
        if not _positive_capacity(row):
            anomaly_codes.append("invalid_capacity_value")
            blocking_codes.append("invalid_capacity_value")

        nominal = _extract_nominal_length(row["vehicle_type"])
        if nominal is not None and _positive_capacity(row):
            delta = abs(float(Decimal(row["inner_length_cm"])) - nominal * 100)
            if delta > 50 and "significant_length_deviation" not in anomaly_codes:
                anomaly_codes.append("significant_length_deviation")

        explicit_level = _normalize_text(row.get("verification_level"))
        if explicit_level:
            verification_level = explicit_level
        elif "代表值" in row["notes"]:
            verification_level = "representative"
        else:
            verification_level = "pending_review"

        row.update({
            "vehicle_type_id": vehicle_type_id,
            "nominal_length_m": nominal,
            "vehicle_group": _vehicle_group(nominal),
            "verification_level": verification_level,
            "verified_at": _normalize_text(row.get("verified_at")),
            "valid_until": _normalize_text(row.get("valid_until")),
            "anomaly_codes": ";".join(dict.fromkeys(anomaly_codes)),
            "has_blocking_anomaly": bool(blocking_codes),
            "source_row_number": offset,
            "source_file_name": _normalize_text(source_file_name),
            "source_record_hash": canonical_source_record_hash(raw),
            "contract_version": CONTRACT_VERSION,
            "generated_at": normalized_as_of.isoformat(),
            "eligibility_evaluated_at": normalized_as_of.isoformat(),
        })
        eligible, interval_errors = _dispatch_eligible(row, normalized_as_of)
        row["dispatch_eligible"] = bool(eligible)
        blocking_codes.extend(code for code in interval_errors if code not in blocking_codes)
        if interval_errors:
            row["has_blocking_anomaly"] = True

        audit = {
            "source_row_number": offset,
            "vehicle_type_id": vehicle_type_id,
            "source_record_hash": row["source_record_hash"],
            "vehicle_group": row["vehicle_group"],
            "verification_level": verification_level,
            "dispatch_eligible": bool(eligible),
            "anomaly_codes": _codes(row["anomaly_codes"]),
            "blocking_codes": list(dict.fromkeys(blocking_codes)),
        }
        audit_records.append(audit)
        if blocking_codes:
            rejected_rows.append(audit)
        output_rows.append(row)

    output = pd.DataFrame(output_rows)
    valid_count = len(output_rows) - len(rejected_rows)
    group_counts = {
        str(key): int(value)
        for key, value in output["vehicle_group"].value_counts().sort_index().items()
    }
    anomaly_lists = output["anomaly_codes"].map(_codes)
    result.update({
        "valid_row_count": valid_count,
        "rejected_rows": rejected_rows,
        "audit_records": audit_records,
        "data": output,
        "quality_metrics": {
            "total_rows": len(output),
            "unique_vehicle_type_ids": int(output["vehicle_type_id"].nunique()),
            "group_counts": group_counts,
            "representative_count": int((output["verification_level"] == "representative").sum()),
            "pending_review_count": int((output["verification_level"] == "pending_review").sum()),
            "dispatch_eligible_count": int(output["dispatch_eligible"].sum()),
            "missing_nominal_length_count": int(output["nominal_length_m"].isna().sum()),
            "significant_length_deviation_count": int(
                anomaly_lists.map(lambda items: "significant_length_deviation" in items).sum()
            ),
            "blocking_anomaly_count": len(rejected_rows),
        },
    })
    if rejected_rows:
        _block(result, "vehicle_type_master_invalid")
    if result["quality_metrics"]["representative_count"]:
        result["warnings"].append("representative_records_not_dispatch_eligible")
    if result["quality_metrics"]["pending_review_count"]:
        result["warnings"].append("pending_review_records_not_dispatch_eligible")
    return result


def build_vehicle_group_mapping(type_df: pd.DataFrame, *, as_of: datetime) -> dict:
    result = _envelope(row_count=len(type_df))
    normalized_as_of, error = _normalize_as_of(as_of)
    if error or normalized_as_of is None:
        _block(result, error or "invalid_timezone")
        return result
    type_column = "vehicle_type" if "vehicle_type" in type_df else "vehicle_type_name"
    id_column = "vehicle_type_id" if "vehicle_type_id" in type_df else "vehicle_id"
    if type_column not in type_df or id_column not in type_df:
        _block(result, "missing_required_fields")
        return result
    data = pd.DataFrame({
        "vehicle_type_id": type_df[id_column].astype(str).str.strip(),
        "nominal_length_m": type_df[type_column].map(_extract_nominal_length),
    })
    data["vehicle_group"] = data["nominal_length_m"].map(_vehicle_group)
    result.update({
        "valid_row_count": len(data),
        "data": data,
        "quality_metrics": {
            "group_counts": {
                str(key): int(value)
                for key, value in data["vehicle_group"].value_counts().sort_index().items()
            },
            "missing_nominal_length_count": int(data["nominal_length_m"].isna().sum()),
        },
        "audit_records": data.to_dict("records"),
    })
    return result


def resolve_vehicle_capacity(instance_row: dict, type_row: dict, *, as_of: datetime) -> dict:
    result = {
        "status": "blocked",
        "capacity_source": None,
        "inner_length_cm": None,
        "inner_width_cm": None,
        "inner_height_cm": None,
        "max_weight_kg": None,
        "verification_level": None,
        "valid_until": None,
        "errors": [],
        "warnings": [],
        "blocking_codes": [],
        "contract_version": CONTRACT_VERSION,
    }
    normalized_as_of, error = _normalize_as_of(as_of)
    if error or normalized_as_of is None:
        result["errors"] = [error or "invalid_timezone"]
        result["blocking_codes"] = [error or "invalid_timezone"]
        return result

    candidates = (
        (instance_row, "instance_verified"),
        (type_row, "type_verified"),
    )
    for row, expected_level in candidates:
        valid, interval_errors = _valid_interval(row or {}, expected_level, normalized_as_of)
        if interval_errors:
            result["warnings"].extend(
                code for code in interval_errors if code not in result["warnings"]
            )
        if not valid:
            continue
        _, end_error = parse_shanghai_datetime(row.get("valid_until"))
        if end_error:
            continue
        result.update({
            "status": "ok",
            "capacity_source": expected_level,
            "inner_length_cm": float(Decimal(_normalize_text(row["inner_length_cm"]))),
            "inner_width_cm": float(Decimal(_normalize_text(row["inner_width_cm"]))),
            "inner_height_cm": float(Decimal(_normalize_text(row["inner_height_cm"]))),
            "max_weight_kg": float(Decimal(_normalize_text(row["max_weight_kg"]))),
            "verification_level": expected_level,
            "valid_until": parse_shanghai_datetime(row.get("valid_until"))[0].isoformat(),
            "errors": [],
            "blocking_codes": [],
        })
        return result

    result["errors"] = ["vehicle_capacity_unverified"]
    result["blocking_codes"] = ["vehicle_capacity_unverified"]
    return result


def audit_daily_vehicle_snapshot(
    snapshot_df: pd.DataFrame,
    type_df: pd.DataFrame,
    *,
    as_of: datetime,
) -> dict:
    result = _envelope(row_count=len(snapshot_df))
    normalized_as_of, error = _normalize_as_of(as_of)
    if error or normalized_as_of is None:
        _block(result, error or "invalid_timezone")
        return result
    missing = [field for field in SNAPSHOT_REQUIRED_FIELDS if field not in snapshot_df]
    if missing:
        _block(result, "missing_required_fields", ",".join(missing))
        return result
    if snapshot_df.empty:
        result.update({"valid_row_count": 0, "data": snapshot_df.copy()})
        return result

    type_id_column = "vehicle_type_id" if "vehicle_type_id" in type_df else "vehicle_id"
    known_types = set(type_df.get(type_id_column, pd.Series(dtype=str)).astype(str).str.strip())
    duplicate_ids = set(
        snapshot_df.loc[
            snapshot_df["vehicle_id"].astype(str).duplicated(keep=False), "vehicle_id"
        ].astype(str)
    )
    rejected = []
    audit_records = []
    valid_rows = []

    for index, series in snapshot_df.iterrows():
        row = series.to_dict()
        codes = []
        vehicle_id = _normalize_text(row.get("vehicle_id"))
        vehicle_type_id = _normalize_text(row.get("vehicle_type_id"))
        if not vehicle_id:
            codes.append("vehicle_id_missing")
        if vehicle_id in duplicate_ids:
            codes.append("vehicle_id_duplicate")
        if vehicle_type_id not in known_types:
            codes.append("unknown_vehicle_type_id")
        if _normalize_text(row.get("availability_status")) not in {
            "available", "assigned", "unavailable", "maintenance", "unknown"
        }:
            codes.append("invalid_availability_status")
        if _normalize_text(row.get("reservation_status")) not in {
            "unreserved", "pending", "reserved", "failed", "expired"
        }:
            codes.append("invalid_reservation_status")

        parsed_times = {}
        for field in (
            "observed_at", "available_from", "available_until",
            "expected_arrival_time", "quote_expire_time",
        ):
            parsed, time_error = parse_shanghai_datetime(row.get(field))
            parsed_times[field] = parsed
            if time_error and time_error not in codes:
                codes.append(time_error)

        observed = parsed_times["observed_at"]
        arrival = parsed_times["expected_arrival_time"]
        start = parsed_times["available_from"]
        end = parsed_times["available_until"]
        quote_end = parsed_times["quote_expire_time"]
        if start is not None and end is not None and start >= end:
            codes.append("invalid_temporal_order")
        if observed is not None and arrival is not None and observed > arrival:
            codes.append("invalid_temporal_order")
        if observed is not None and quote_end is not None and observed > quote_end:
            codes.append("invalid_temporal_order")

        pricing_mode = _normalize_text(row.get("pricing_mode"))
        if pricing_mode not in {"all_in", "component"}:
            codes.append("invalid_pricing_mode")
        if pricing_mode == "all_in":
            try:
                quote = Decimal(_normalize_text(row.get("all_in_quote")))
                if not quote.is_finite() or quote < 0:
                    raise InvalidOperation
            except (InvalidOperation, ValueError):
                codes.append("invalid_all_in_quote")

        codes = list(dict.fromkeys(codes))
        audit = {
            "row_number": int(index) + 2 if isinstance(index, int) else str(index),
            "vehicle_id": vehicle_id,
            "vehicle_type_id": vehicle_type_id,
            "blocking_codes": codes,
        }
        audit_records.append(audit)
        if codes:
            rejected.append(audit)
        else:
            valid_rows.append(index)

    result.update({
        "valid_row_count": len(valid_rows),
        "rejected_rows": rejected,
        "audit_records": audit_records,
        "data": snapshot_df.copy(),
        "quality_metrics": {
            "total_rows": len(snapshot_df),
            "valid_rows": len(valid_rows),
            "rejected_rows": len(rejected),
        },
    })
    if rejected:
        for audit in rejected:
            for code in audit["blocking_codes"]:
                if code not in result["blocking_codes"]:
                    result["blocking_codes"].append(code)
        result["status"] = "blocked"
        result["errors"] = list(result["blocking_codes"])
    return result
