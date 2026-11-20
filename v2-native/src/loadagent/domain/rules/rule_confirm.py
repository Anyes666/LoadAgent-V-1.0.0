"""
LoadAgent 规则确认模块
=======================
生成 Streamlit 规则选择 UI 的数据结构。
"""

# ── 规则库定义（V2 五级分层：hard / warning / info / report_only / manual_review）──
RULES_REGISTRY = [
    # ═══ 第一级：安全底线（hard/fail）— 违反即阻断 ═══
    {
        "rule_id": "R001",
        "rule_name": "车辆超重检查",
        "description": "同一车辆装载货物总重量不得超过车辆额定载重（法律硬约束）",
        "severity": "hard",
        "default_enabled": True,
        "risk_if_disabled": "—（不可禁用）",
    },
    {
        "rule_id": "R002",
        "rule_name": "货物超尺寸检查",
        "description": "货物任一维度（考虑旋转后）不得超过车厢内尺寸（物理硬约束）",
        "severity": "hard",
        "default_enabled": True,
        "risk_if_disabled": "—（不可禁用）",
    },
    {
        "rule_id": "R003",
        "rule_name": "空间碰撞检测",
        "description": "两件货物不能在车厢内占据同一空间（物理硬约束）",
        "severity": "hard",
        "default_enabled": True,
        "risk_if_disabled": "—（不可禁用）",
    },
    {
        "rule_id": "R004",
        "rule_name": "不可倒置检查",
        "description": "标记为不可倒置的货物必须保持原始方向（高度朝上），防止液体泄漏或设备损坏",
        "severity": "hard",
        "default_enabled": True,
        "risk_if_disabled": "—（不可禁用）",
    },
    {
        "rule_id": "R005",
        "rule_name": "易碎品禁压检查",
        "description": "标记为易碎品的货物上方不能放置其他货物，防止货损赔付",
        "severity": "hard",
        "default_enabled": True,
        "risk_if_disabled": "—（不可禁用）",
    },
    {
        "rule_id": "R006",
        "rule_name": "倒箱风险检查",
        "description": "先卸货的货物不能被后卸货的货物挡住卸货通道（后送先装原则）",
        "severity": "hard",
        "default_enabled": True,
        "risk_if_disabled": "—（不可禁用）",
    },
    {
        "rule_id": "R012",
        "rule_name": "液体直立检查",
        "description": "液体货物（category=液体）必须直立放置，不可倒置或侧放",
        "severity": "hard",
        "default_enabled": True,
        "risk_if_disabled": "—（不可禁用）",
    },
    {
        "rule_id": "R013",
        "rule_name": "危险品隔离检查",
        "description": "危险品（category=危险品）需与其他货物保持≥20cm安全距离",
        "severity": "hard",
        "default_enabled": True,
        "risk_if_disabled": "—（不可禁用）",
    },
    # ═══ 第二级：警告（warning）— 需关注但可不阻断 ═══
    {
        "rule_id": "R008",
        "rule_name": "重心约束检查",
        "description": "检查货物 X/Y 水平加权重心是否在配置范围内；不评估竖向重心或轴荷",
        "severity": "warning",
        "default_enabled": True,
        "risk_if_disabled": "水平重心偏离配置范围可能增加车辆操控或侧翻风险",
    },
    # ═══ 第三级：提示（info）— 不阻断、不告警，仅信息提示 ═══
    {
        "rule_id": "R007",
        "rule_name": "重货底置建议",
        "description": "单件重量超过阈值的货物建议放在车厢底层，降低重心、保护下方货物",
        "severity": "info",
        "default_enabled": True,
        "risk_if_disabled": "重货可能放置在中上层，增加运输途中货物移位或倾覆风险",
    },
    {
        "rule_id": "R010",
        "rule_name": "完全支撑检查",
        "description": "检查非底层货物四个角点是否都有下方支撑，防止倾斜倒塌（翁新月论文）",
        "severity": "info",
        "default_enabled": True,
        "risk_if_disabled": "部分悬空货物可能在运输中倾斜或倒塌，造成货损",
    },
    {
        "rule_id": "R014",
        "rule_name": "非标准货物固定提示",
        "description": "圆柱体、球体、不规则等非标准形状货物需确认固定措施",
        "severity": "info",
        "default_enabled": True,
        "risk_if_disabled": "非标准货物运输途中可能发生滚动、移位，增加货损风险",
    },
    # ═══ 第四级：仅记录（report_only）— 仅输出到报告，不参与 UI 状态判定 ═══
    {
        "rule_id": "R009",
        "rule_name": "倒箱次数统计",
        "description": "统计每辆车倒箱货物对数量并估算耗时，供调度员评估（翁新月论文）",
        "severity": "report_only",
        "default_enabled": True,
        "risk_if_disabled": "无法预估倒箱耗时，可能影响装车效率评估",
    },
    {
        "rule_id": "R011",
        "rule_name": "装载率门槛提醒",
        "description": "单车体积装载率低于80%时提示换小车或拼车（陈星论文发车规则）",
        "severity": "report_only",
        "default_enabled": True,
        "risk_if_disabled": "低装载率发车造成运力浪费，增加单位货物运输成本",
    },
    # ═══ 第五级：人工复核（manual_review）— 预留，暂无规则归入 ═══
]


def get_rules_registry():
    """返回规则注册表（供 Streamlit 页面使用）。"""
    return RULES_REGISTRY


def get_hard_rules():
    """返回所有 hard 规则（安全底线，不可禁用）。"""
    return [r for r in RULES_REGISTRY if r["severity"] == "hard"]


def get_warning_rules():
    """返回所有 warning 规则（用户可选择禁用）。"""
    return [r for r in RULES_REGISTRY if r["severity"] == "warning"]


def get_info_rules():
    """返回所有 info 规则（提示级别，不阻断）。"""
    return [r for r in RULES_REGISTRY if r["severity"] == "info"]


def get_report_only_rules():
    """返回所有 report_only 规则（仅记录，不影响 UI 状态）。"""
    return [r for r in RULES_REGISTRY if r["severity"] == "report_only"]


def build_confirm_message(enabled_ids: list, disabled_ids: list) -> str:
    """
    生成规则确认结果话术。

    参数
    ----
    enabled_ids : list  用户启用的规则 ID 列表
    disabled_ids : list 用户跳过的规则 ID 列表

    返回
    ----
    str  确认话术
    """
    # 查找规则名称
    id_to_name = {r["rule_id"]: r["rule_name"] for r in RULES_REGISTRY}
    id_to_risk = {r["rule_id"]: r["risk_if_disabled"] for r in RULES_REGISTRY}

    enabled_names = [id_to_name.get(rid, rid) for rid in enabled_ids]
    disabled_names = [id_to_name.get(rid, rid) for rid in disabled_ids]

    lines = []
    lines.append("## 规则确认结果")
    lines.append("")

    if enabled_names:
        lines.append(f"**已启用的规则（{len(enabled_names)} 条）：**")
        for name in enabled_names:
            lines.append(f"- {name}")
        lines.append("")

    if disabled_names:
        lines.append(f"**已跳过的规则（{len(disabled_names)} 条），请注意相关风险：**")
        for rid in disabled_ids:
            name = id_to_name.get(rid, rid)
            risk = id_to_risk.get(rid, "未知风险")
            lines.append(f"- {name}：{risk}")
        lines.append("")

    if not disabled_names:
        lines.append("所有规则均已启用。")

    return "\n".join(lines)


# ── 规则名称映射表（供 report_renderer / report_exporter 共用，避免重复定义）──
RULE_NAMES = {
    "R001": "车辆超重",
    "R002": "货物超尺寸",
    "R003": "空间碰撞",
    "R004": "不可倒置",
    "R005": "易碎品禁压",
    "R006": "倒箱风险",
    "R007": "重货底置",
    "R008": "重心约束",
    "R009": "倒箱次数统计",
    "R010": "完全支撑检查",
    "R011": "装载率门槛提醒",
    "R012": "液体直立检查",
    "R013": "危险品隔离检查",
    "R014": "非标准货物固定",
}


def get_rule_name(rule_id: str) -> str:
    """
    获取规则中文名称（公共函数，供 report_renderer / report_exporter 共用）。
    替代两文件中各自重复定义的 _rule_name()。
    """
    return RULE_NAMES.get(rule_id, rule_id)


# ═══════════════════════════════════════════════════════════
# 测试
# ═══════════════════════════════════════════════════════════
if __name__ == "__main__":
    print("=" * 50)
    print("  规则清单")
    print("=" * 50)
    for r in RULES_REGISTRY:
        severity_badges = {
            "hard": "[HARD]",
            "warning": "[WARN]",
            "info": "[INFO]",
            "report_only": "[REPT]",
            "manual_review": "[REVW]",
        }
        badge = severity_badges.get(r["severity"], "[???]")
        default = "默认启用" if r["default_enabled"] else "默认关闭"
        print(f"  {badge} {r['rule_id']} {r['rule_name']} ({default})")
        print(f"         {r['description']}")

    print(f"\n  hard 规则: {len(get_hard_rules())} 条（安全底线，不可禁用）")
    print(f"  warning 规则: {len(get_warning_rules())} 条（用户可选择禁用）")
    print(f"  info 规则: {len(get_info_rules())} 条（提示级别）")
    print(f"  report_only 规则: {len(get_report_only_rules())} 条（仅记录）")

    # 测试话术
    print(f"\n{'=' * 50}")
    print("  确认话术示例")
    print(f"{'=' * 50}")

    # 全部启用
    msg1 = build_confirm_message(
        ["R001", "R002", "R003", "R004", "R005", "R006", "R007", "R008", "R009", "R010", "R011"], []
    )
    print(msg1)

    # 跳过了 R009 和 R011
    msg2 = build_confirm_message(
        ["R001", "R002", "R003", "R004", "R005", "R006", "R007", "R008", "R010"], ["R009", "R011"]
    )
    print()
    print(msg2)
