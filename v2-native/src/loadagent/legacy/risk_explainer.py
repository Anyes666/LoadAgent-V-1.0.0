"""
LoadAgent 风险解释器
=====================
将规则引擎的结构化违规记录翻译为带四要素的风险报告：
风险名称、涉及货物、为什么有风险、建议怎么复核。
"""

import pandas as pd


# ── 风险模板库 ──
RISK_TEMPLATES = {
    "R001": {
        "name": "车辆超重",
        "why": "车辆 {vehicle_id} 已装载货物总重超过额定载重 {max}kg，属于法律和物理双重硬约束，车辆不可上路。",
        "check": "请确认 {vehicle_id} 的实际载重，减少 {excess}kg 以上货物，或换用更大吨位车型后重新配载。",
        "severity": "hard",
    },
    "R002": {
        "name": "货物超尺寸",
        "why": "货物 {cargo_id} 的{dim_cn}度超出车辆 {vehicle_id} 的车厢内{dim_cn}，门关不上或超出车厢轮廓，物理上无法装载。",
        "check": "请确认 {cargo_id} 的实际尺寸。若尺寸无误，需换用更大车厢的车型或拆分货物为多件。",
        "severity": "hard",
    },
    "R003": {
        "name": "空间碰撞",
        "why": "货物 {cargo_id} 在车厢中放置的位置与已装货物重叠，两件货物无法占据同一物理空间。",
        "check": "请调整 {cargo_id} 的坐标 (x,y,z) 或旋转方向，避开已占用空间后重新运行装箱算法。",
        "severity": "hard",
    },
    "R004": {
        "name": "不可倒置违规",
        "why": "货物 {cargo_id} 标记为不可倒置（can_rotate=no），但在装车方案中被旋转了方向。桶装液体可能泄漏、精密设备可能损坏。",
        "check": "请将 {cargo_id} 的方向改回默认（高度朝上，orientation=0），确认货物上的「此面朝上」标记与实际放置方向一致。",
        "severity": "hard",
    },
    "R005": {
        "name": "易碎品被压",
        "why": "易碎货物 {cargo_id} 的上方放置了其他货物。运输途中颠簸可能导致上方货物挤压易碎品，造成货损和赔付。",
        "check": "请将 {cargo_id} 移至车厢最上层，或将其上方货物挪到其他位置。现场装车时在 {cargo_id} 顶部放置「禁止堆叠」标识。",
        "severity": "hard",
    },
    "R006": {
        "name": "倒箱风险",
        "why": "货物 {cargo_id} 应在较早站点卸货，但被放置于车厢深处，被后卸货物挡住了卸货通道。到达卸货点时需把外面货物全部搬出才能取出，每次倒箱耗时 30-60 分钟且有货损风险。",
        "check": "请交换涉及货物的位置：卸货早的货物放车厢门口方向（x 坐标小），卸货晚的货物放车厢深处（x 坐标大）。现场装车时严格按装车顺序表执行。",
        "severity": "hard",
    },
    "R007": {
        "name": "重货未置底层",
        "why": "单件重 {weight}kg 的货物 {cargo_id} 未放置在车厢底层（z>0），可能抬高整车重心，增加转弯侧翻风险和下方货物受压变形风险。",
        "check": "建议将 {cargo_id} 调整到车厢底层（z=0）。如现场确认下方货物承重足够且重心稳定，可忽略此提示并签字确认。",
        "severity": "warning",
    },
}


def fold_risks(risk_df: pd.DataFrame) -> pd.DataFrame:
    """
    将逐条展开的风险 DataFrame 按 (risk_name, severity, vehicle_id) 聚合折叠。

    折叠后每组保留：
    - count：违规条数
    - cargo_id：前 3 件代表性货物 + "等 N 件"
    - why/check：用第一条作为代表

    适用于 explain_risks() 的输出。
    """
    if len(risk_df) == 0:
        return risk_df

    groups = risk_df.groupby(["risk_name", "severity", "vehicle_id"], sort=False)
    folded_rows = []

    for (risk_name, severity, vehicle_id), group in groups:
        n = len(group)
        seen = set()
        unique_cids = []
        for c in group["cargo_id"]:
            for part in str(c).split("&"):
                p = part.strip()
                if p and p not in seen:
                    seen.add(p)
                    unique_cids.append(p)

        if len(unique_cids) > 3:
            cargo_summary = ", ".join(unique_cids[:3]) + f" 等 {len(unique_cids)} 件"
        else:
            cargo_summary = ", ".join(unique_cids)

        first = group.iloc[0]
        folded_rows.append({
            "risk_id": f'{first["risk_id"].rsplit("-", 1)[0]}-fold',
            "risk_name": risk_name,
            "severity": severity,
            "cargo_id": cargo_summary,
            "vehicle_id": vehicle_id,
            "why": first["why"],
            "check": first["check"],
            "count": n,
        })

    result = pd.DataFrame(
        folded_rows,
        columns=["risk_id", "risk_name", "severity", "cargo_id",
                 "vehicle_id", "why", "check", "count"],
    )
    return result.sort_values(["severity", "risk_name"]).reset_index(drop=True)


def explain_risks(risk_results: list, cargo_df: pd.DataFrame = None) -> pd.DataFrame:
    """
    将规则引擎输出翻译为结构化风险报告。

    参数
    ----
    risk_results : list[dict]
        rule_engine.run_all_checks() 的返回值。
        每项含 rule_id, status, violations。
    cargo_df : pd.DataFrame or None
        货物表（可选，用于补充重量等信息）。

    返回
    ----
    pd.DataFrame
        列：risk_id, risk_name, severity, cargo_id, vehicle_id, why, check
    """
    rows = []

    # 构建 cargo_id → weight 映射
    weight_map = {}
    if cargo_df is not None and "cargo_id" in cargo_df.columns and "weight_kg" in cargo_df.columns:
        weight_map = dict(zip(cargo_df["cargo_id"], cargo_df["weight_kg"]))

    for rr in risk_results:
        rule_id = rr.get("rule_id", "?")
        template = RISK_TEMPLATES.get(rule_id)
        if template is None:
            continue

        for i, v in enumerate(rr.get("violations", [])):
            # 解析涉及的所有 cargo_id（可能是 "C01 & C05" 格式）
            cids_raw = v.get("cargo_id", "?")
            cargo_ids = [x.strip() for x in str(cids_raw).split("&")]

            # 从 problem 字段中提取数字信息（如超出的重量/尺寸）
            problem = v.get("problem", "")
            vehicle_id = v.get("vehicle_id", "?")

            # 提取数值：超出 X kg / X cm
            excess = _extract_number(problem, "超出") or "?"
            max_val = _extract_number(problem, "限载") or _extract_number(problem, "上限") or "?"
            weight = weight_map.get(cargo_ids[0], "?") if cargo_ids else "?"

            # 提取维度中文名
            dim_cn = "?"
            for kw in ["长", "宽", "高"]:
                if kw in problem:
                    dim_cn = kw
                    break

            # 填充模板
            ctx = {
                "vehicle_id": vehicle_id,
                "cargo_id": cids_raw,
                "excess": excess,
                "max": max_val,
                "dim_cn": dim_cn,
                "weight": weight,
            }

            rows.append({
                "risk_id": f"{rule_id}-{i + 1}",
                "risk_name": template["name"],
                "severity": template["severity"],
                "cargo_id": cids_raw,
                "vehicle_id": vehicle_id,
                "why": template["why"].format(**ctx),
                "check": template["check"].format(**ctx),
            })

    return pd.DataFrame(rows, columns=[
        "risk_id", "risk_name", "severity", "cargo_id", "vehicle_id", "why", "check",
    ])


def _extract_number(text: str, keyword: str) -> str:
    """从文本中提取关键字后面的数字。如 '超出88kg' → '88'"""
    import re
    pattern = keyword + r"\s*(\d+\.?\d*)"
    m = re.search(pattern, text)
    return m.group(1) if m else ""


def explain_risks_text(risk_results: list, cargo_df: pd.DataFrame = None) -> str:
    """
    与 explain_risks 相同，但输出纯文本（适合终端打印或 Agent 朗读）。
    默认使用折叠模式，大幅减少行数。
    """
    df = explain_risks(risk_results, cargo_df)
    if len(df) == 0:
        return "规则检查全部通过，未发现风险项。"

    # 折叠
    folded = fold_risks(df)
    unfolded_count = len(df)
    folded_count = len(folded)

    hard_folded = len(folded[folded["severity"] == "hard"])
    warn_folded = len(folded[folded["severity"] == "warning"])

    lines = []
    lines.append(f"共检出 {unfolded_count} 项风险（折叠后 {folded_count} 组）。")
    lines.append(f"HARD {hard_folded} 组，WARNING {warn_folded} 组。")
    lines.append("")

    for i, (_, row) in enumerate(folded.iterrows(), 1):
        badge = "[HARD]" if row["severity"] == "hard" else "[WARN]"
        lines.append(f"{i}. {badge} {row['risk_name']}（{row['count']} 条违规）")
        lines.append(f"   车辆：{row['vehicle_id']}")
        lines.append(f"   涉及货物：{row['cargo_id']}")
        lines.append(f"   原因：{row['why'][:100]}")
        lines.append("")

    return "\n".join(lines)


# ═══════════════════════════════════════════════════════════
# 测试
# ═══════════════════════════════════════════════════════════
if __name__ == "__main__":
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

    from src.planner import run_planning

    print("=" * 60)
    print("  LoadAgent 风险解释器 — 测试")
    print("=" * 60)

    data_dir = str(Path(__file__).resolve().parents[3] / "data" / "sample")
    result = run_planning(
        cargo_file=str(Path(data_dir) / "cargo_template.csv"),
        vehicle_file=str(Path(data_dir) / "vehicle_template.csv"),
    )

    # 生成风险报告
    risk_df = explain_risks(result["post_check"], result["cargo_df"])

    print(f"\n  检出风险：{len(risk_df)} 条")
    if len(risk_df) > 0:
        print(f"  hard: {len(risk_df[risk_df['severity']=='hard'])} 条")
        print(f"  warn: {len(risk_df[risk_df['severity']=='warning'])} 条")

        # 保存 CSV
        import os
        from src.data_loader import get_output_dir
        cfg_dir = get_output_dir()
        report_dir = os.path.join(cfg_dir, "风险报告")
        os.makedirs(report_dir, exist_ok=True)
        csv_path = os.path.join(report_dir, "risk_report.csv")
        risk_df.to_csv(csv_path, index=False, encoding="utf-8-sig")
        print(f"\n  风险报告已保存：{csv_path}")

        # 打印前 3 条
        print(f"\n  前 3 条风险：")
        for i, (_, row) in enumerate(risk_df.head(3).iterrows(), 1):
            print(f"  {i}. [{row['severity']}] {row['risk_name']}")
            print(f"     涉及：{row['cargo_id']}")
            print(f"     原因：{row['why'][:80]}...")
            print(f"     建议：{row['check'][:80]}...")
            print()

    # ── 测试纯文本输出 ──
    print("\n  [纯文本输出]")
    print(explain_risks_text(result["post_check"], result["cargo_df"])[:500])

    print(f"\n{'=' * 60}")
    print("  测试完成")
    print(f"{'=' * 60}")
