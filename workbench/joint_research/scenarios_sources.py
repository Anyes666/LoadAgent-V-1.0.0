"""Field-level provenance for the shared research input. Never infers real measurement from a value."""
from collections import Counter


SOURCES = {"measured", "reported", "synthetic", "estimated", "derived", "unknown"}
HU_FIELDS = {
    "l": "mm", "w": "mm", "h": "mm", "kg": "kg", "rotate": "bool",
    "top_load_kg": "kg", "can_stack": "bool", "group": "class",
}


def observed_provenance(hu, field):
    """Expand a source record including a per-field override when supplied by an importer."""
    if field not in HU_FIELDS:
        raise ValueError(f"未登记的 HU 物理字段 {field}")
    value = hu["observed"][field]
    override = hu.get("field_meta", {}).get("observed." + field, {})
    source = override.get("source", hu.get("observation_source", "unknown"))
    if source not in SOURCES:
        raise ValueError(f"{hu['id']}.{field} 未登记的数据来源")
    if value is None:
        source = "unknown"
    row = {
        "object_id": hu["id"], "field": field, "value": value, "unit": HU_FIELDS[field],
        "source": source, "source_ref": override.get("source_ref"),
        "observed_at": override.get("observed_at", hu.get("ready")),
        "known_at": override.get("known_at", hu.get("known")), "verified": False,
        "version": override.get("version", hu.get("observation_version")),
        "template_id": hu.get("template_id"), "template_version": hu.get("template_version"),
        "parent_source": override.get("parent_source"),
    }
    if source == "synthetic":
        row["source_ref"] = row["source_ref"] or ("scenarios.make_world/" + str(hu.get("observation_basis", "synthetic")))
    if source in {"reported", "measured", "derived"} and override.get("verified") is True:
        if not row["source_ref"] or row["observed_at"] is None or row["known_at"] is None or not row["version"]:
            raise ValueError(f"{hu['id']}.{field} 缺来源引用、时点或版本，不能标记已核实")
        if source == "derived" and row["parent_source"] not in SOURCES:
            raise ValueError(f"{hu['id']}.{field} 派生数据缺父来源")
        row["verified"] = True
    return row


def field_coverage(world):
    counts = {field: Counter() for field in HU_FIELDS}
    verified = Counter()
    for hu in world["hus"]:
        for field in HU_FIELDS:
            record = observed_provenance(hu, field)
            counts[field][record["source"]] += 1
            verified[field] += int(record["verified"])
    return {k: {"by_source": dict(v), "verified": verified[k]} for k, v in counts.items()}
