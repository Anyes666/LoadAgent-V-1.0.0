# -*- coding: utf-8 -*-
"""
可视化引擎 (Visualization Engine)
=================================
- 分层视图数据生成：按高度范围将货物分组到不同层
- PDF报告导出：将装载方案导出为结构化PDF
- 增强版3D可视化数据：含层信息、类别信息等
"""

import io
import html
import json
import math
import os
import uuid
from datetime import datetime
from pathlib import Path
from typing import List, Dict, Tuple, Optional
from collections import defaultdict

from .models import CargoItem, Vehicle, Placement, RiskItem, LoadingPlan


def _html_text(value) -> str:
    """将方案或导入数据中的文本转义后再写入 HTML。"""
    return html.escape(str(value), quote=True)


class LayerVisualizer:
    """
    分层可视化引擎
    将车厢高度划分为多个可视层，每层可独立显示/隐藏
    """

    DEFAULT_LAYER_COUNT = 4  # 默认4层

    LAYER_COLORS = [
        "#2196F3",  # 蓝色 - 底层
        "#4CAF50",  # 绿色 - 中下层
        "#FF9800",  # 橙色 - 中上层
        "#E91E63",  # 粉色 - 上层
        "#9C27B0",  # 紫色 - 顶层
    ]

    LAYER_COLORS_RGB = [
        0x2196F3,
        0x4CAF50,
        0xFF9800,
        0xE91E63,
        0x9C27B0,
    ]

    @classmethod
    def compute_layers(
        cls, vehicle: Vehicle, placements: List[Placement], num_layers: int = None
    ) -> Dict:
        """
        按车厢高度划分为可视层，将每个货物归入对应层

        参数:
            vehicle: 车辆信息
            placements: 货物放置列表
            num_layers: 层数（默认4层）

        返回:
            {
                "layer_count": 4,
                "vehicle_height": 260,
                "layers": [
                    {
                        "index": 0,
                        "name": "第1层 (0-65cm)",
                        "z_min": 0, "z_max": 65,
                        "color": "#2196F3",
                        "item_count": 10,
                        "items": [...]
                    },
                    ...
                ],
                "items": [...]  # 含layer_index的完整货物列表
            }
        """
        if num_layers is None:
            num_layers = cls.DEFAULT_LAYER_COUNT

        veh_height = vehicle.height
        layer_height = veh_height / num_layers

        layers = []
        for i in range(num_layers):
            z_min = round(i * layer_height, 1)
            z_max = round((i + 1) * layer_height, 1) if i < num_layers - 1 else veh_height
            layers.append({
                "index": i,
                "name": f"第{i + 1}层 ({z_min:.0f}-{z_max:.0f}cm)",
                "z_min": z_min,
                "z_max": z_max,
                "color": cls.LAYER_COLORS[i % len(cls.LAYER_COLORS)],
                "color_rgb": cls.LAYER_COLORS_RGB[i % len(cls.LAYER_COLORS_RGB)],
                "item_count": 0,
                "total_weight": 0.0,
                "items": [],
                "visible": True,
            })

        items_data = []
        for p in placements:
            # 货物的Z轴中点归入对应层
            z_mid = p.z + p.height / 2
            layer_idx = min(int(z_mid / layer_height), num_layers - 1)

            item_entry = {
                "id": p.cargo_id,
                "name": p.cargo_name,
                "x": round(p.x, 1),
                "y": round(p.y, 1),
                "z": round(p.z, 1),
                "length": round(p.length, 1),
                "width": round(p.width, 1),
                "height": round(p.height, 1),
                "weight": p.weight,
                "destination": p.destination,
                "category": p.category,
                "sequence": p.sequence_order,
                "layer_index": layer_idx,
                "layer_name": layers[layer_idx]["name"],
                "z_mid": round(z_mid, 1),
            }
            layers[layer_idx]["items"].append(item_entry)
            layers[layer_idx]["item_count"] += 1
            layers[layer_idx]["total_weight"] += p.weight
            items_data.append(item_entry)

        return {
            "layer_count": num_layers,
            "vehicle_height": veh_height,
            "layer_height": round(layer_height, 1),
            "layers": [
                {
                    "index": l["index"],
                    "name": l["name"],
                    "z_min": l["z_min"],
                    "z_max": l["z_max"],
                    "color": l["color"],
                    "color_rgb": l["color_rgb"],
                    "item_count": l["item_count"],
                    "total_weight": round(l["total_weight"], 1),
                    "visible": l["visible"],
                }
                for l in layers
            ],
            "items": items_data,
        }

    @classmethod
    def get_layer_summary(cls, plan: LoadingPlan, num_layers: int = None,
                          layer_data: Dict = None) -> Dict:
        """
        获取分层摘要信息
        可传入预计算的 layer_data 避免重复计算
        """
        if not plan.placed_items:
            return {"layer_count": 0, "layers": []}

        if layer_data is None:
            layer_data = cls.compute_layers(plan.vehicle, plan.placed_items, num_layers)

        summary_layers = []
        for l in layer_data["layers"]:
            summary_layers.append({
                "index": l["index"],
                "name": l["name"],
                "color": l["color"],
                "item_count": l["item_count"],
                "total_weight": l["total_weight"],
                "weight_percent": round(
                    l["total_weight"] / plan.total_weight * 100, 1
                ) if plan.total_weight > 0 else 0,
            })

        return {
            "layer_count": layer_data["layer_count"],
            "vehicle_height": layer_data["vehicle_height"],
            "layer_height": layer_data["layer_height"],
            "layers": summary_layers,
        }

    @classmethod
    def compute_layer_slices(
        cls, vehicle: Vehicle, placements: List[Placement], num_layers: int = None
    ) -> List[Dict]:
        """
        按高度切片生成分层俯视图数据。

        与 compute_layers 的“按货物中心点归层”不同，这里只要货物高度区间与
        某层相交，就会出现在该层，用于展示跨层高货物。
        """
        if not placements:
            return []
        if num_layers is None:
            num_layers = cls.DEFAULT_LAYER_COUNT

        layer_height = vehicle.height / num_layers
        slices = []
        for i in range(num_layers):
            z_min = i * layer_height
            z_max = vehicle.height if i == num_layers - 1 else (i + 1) * layer_height
            items = [
                p for p in placements
                if p.z < z_max and (p.z + p.height) > z_min
            ]
            slices.append({
                "index": i,
                "name": f"第{i + 1}层",
                "z_min": z_min,
                "z_max": z_max,
                "items": items,
            })
        return slices


class PDFReportGenerator:
    """
    PDF报告生成器
    将装载方案导出为PDF报告，包含：
    - 方案概览
    - 统计面板
    - 分层详情
    - 装车顺序
    - 风险提示
    - 目的地图例
    """

    @staticmethod
    def _is_executable(plan: LoadingPlan) -> bool:
        """旧方案模型将规则硬失败映射为 DANGER 风险。"""
        return not any(str(risk.level).upper() == "DANGER" for risk in plan.risks)

    @staticmethod
    def _blocked_report_html(plan: LoadingPlan) -> str:
        risk_rows = "".join(
            f"<li>{_html_text(risk.code)}：{_html_text(risk.message)}</li>"
            for risk in plan.risks
            if str(risk.level).upper() == "DANGER"
        ) or "<li>方案存在未通过的硬安全校验。</li>"
        return f"""<!DOCTYPE html>
<html lang=\"zh-CN\"><head><meta charset=\"UTF-8\"><title>方案不可执行</title></head>
<body><h1>方案不可执行</h1><p>方案编号：{_html_text(plan.plan_id)}</p>
<p>该方案包含硬安全失败，不能生成正常装载报告或用于现场执行。</p>
<h2>阻断原因</h2><ul>{risk_rows}</ul></body></html>"""

    @staticmethod
    def generate_report_html(plan: LoadingPlan, layer_data: Dict,
                              cost_data: Dict = None, distance_km: float = 0) -> str:
        """
        生成PDF报告HTML（供 weasyprint 渲染或浏览器打印）
        返回完整HTML字符串

        参数:
            plan: 装载方案
            layer_data: 分层数据
            cost_data: 费用明细 (可选)
            distance_km: 运输距离 (可选)
        """
        if not PDFReportGenerator._is_executable(plan):
            return PDFReportGenerator._blocked_report_html(plan)

        vehicle = plan.vehicle
        layer_layers = layer_data.get("layers", [])
        # 直接复用已计算的 layer_data，避免重复 compute_layers
        layer_summary = {
            "layer_count": layer_data.get("layer_count", 0),
            "vehicle_height": layer_data.get("vehicle_height", vehicle.height),
            "layer_height": layer_data.get("layer_height", 0),
            "layers": [
                {
                    "index": l["index"],
                    "name": l["name"],
                    "color": l["color"],
                    "item_count": l["item_count"],
                    "total_weight": l["total_weight"],
                    "weight_percent": round(
                        l["total_weight"] / plan.total_weight * 100, 1
                    ) if plan.total_weight > 0 else 0,
                }
                for l in layer_layers
            ],
        }

        # 目的地统计
        dest_stats = defaultdict(lambda: {"count": 0, "weight": 0.0, "volume": 0.0})
        for p in plan.placed_items:
            dest_stats[p.destination]["count"] += 1
            dest_stats[p.destination]["weight"] += p.weight
            dest_stats[p.destination]["volume"] += p.length * p.width * p.height

        # 类别统计
        cat_stats = defaultdict(lambda: {"count": 0, "weight": 0.0})
        for p in plan.placed_items:
            cat_stats[p.category]["count"] += 1
            cat_stats[p.category]["weight"] += p.weight

        # 生成HTML
        # 从 layer_data 的 items 按层分组
        all_items = layer_data.get("items", [])
        items_by_layer = defaultdict(list)
        for item in all_items:
            items_by_layer[item.get("layer_index", 0)].append(item)

        layers_html = ""
        for l in layer_layers:
            l_idx = l["index"]
            l_items = items_by_layer.get(l_idx, [])
            items_html = ""
            for item in l_items[:50]:  # 每层最多显示50项
                items_html += f"""
                <tr>
                    <td>{_html_text(item['name'])}</td>
                    <td>{item['length']}×{item['width']}×{item['height']}</td>
                    <td>{item['weight']}kg</td>
                    <td>{_html_text(item['destination'])}</td>
                    <td>#{item['sequence']}</td>
                </tr>"""
            layers_html += f"""
            <h3 style="color:{_html_text(l['color'])};margin-top:20px">■ {_html_text(l['name'])} — {l['item_count']}件, {l['total_weight']}kg</h3>
            <table>
                <thead><tr><th>货物名称</th><th>尺寸(cm)</th><th>重量</th><th>目的地</th><th>序号</th></tr></thead>
                <tbody>{items_html}</tbody>
            </table>"""

        dest_rows = ""
        for dest, stats in dest_stats.items():
            dest_rows += f"""<tr><td>{_html_text(dest)}</td><td>{stats['count']}</td><td>{round(stats['weight'], 1)}kg</td><td>{round(stats['volume'] / 1e6, 3)}m³</td></tr>"""

        cat_rows = ""
        for cat, stats in cat_stats.items():
            cat_rows += f"""<tr><td>{_html_text(cat)}</td><td>{stats['count']}</td><td>{round(stats['weight'], 1)}kg</td></tr>"""

        seq_rows = ""
        for s in (plan.load_sequence or [])[:100]:
            seq_rows += f"""<tr><td>#{s.sequence_order}</td><td>{_html_text(s.cargo_name)}</td><td>{_html_text(s.destination)}</td><td>{s.weight}kg</td><td>X:{s.x:.0f} Y:{s.y:.0f} Z:{s.z:.0f}</td></tr>"""

        risk_rows = ""
        for r in plan.risks:
            level_color = {"DANGER": "#f44336", "WARNING": "#FF9800", "SAFE": "#4CAF50"}.get(r.level, "#78909C")
            risk_rows += f"""
            <tr>
                <td style="color:{level_color};font-weight:bold">{'🔴' if r.level=='DANGER' else '🟡' if r.level=='WARNING' else '🟢'} {_html_text(r.level)}</td>
                <td>{_html_text(r.message)}</td>
                <td>{_html_text(r.suggestion)}</td>
            </tr>"""

        # 层利用率
        layer_util_rows = ""
        for l in layer_summary.get("layers", []):
            layer_util_rows += f"""<tr><td style="color:{_html_text(l['color'])}">■ {_html_text(l['name'])}</td><td>{l['item_count']}件</td><td>{l['total_weight']}kg</td><td>{l['weight_percent']}%</td></tr>"""

        html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<title>装载方案报告 - {_html_text(plan.plan_id)}</title>
<style>
    *{{margin:0;padding:0;box-sizing:border-box}}
    body{{font-family:'Microsoft YaHei',sans-serif;color:#333;padding:30px;max-width:900px;margin:0 auto}}
    .header{{text-align:center;border-bottom:3px solid #2196F3;padding-bottom:16px;margin-bottom:24px}}
    .header h1{{font-size:24px;color:#2196F3}}
    .header .subtitle{{font-size:14px;color:#78909C;margin-top:4px}}
    h2{{font-size:18px;color:#37474F;margin-top:24px;margin-bottom:12px;border-left:4px solid #2196F3;padding-left:10px}}
    h3{{font-size:15px;color:#546E7A;margin-top:16px;margin-bottom:8px}}
    .stats-grid{{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:20px}}
    .stat-card{{background:#f5f7fa;border-radius:8px;padding:14px;text-align:center}}
    .stat-card .value{{font-size:24px;font-weight:700;color:#D32F2F}}
    .stat-card .label{{font-size:12px;color:#78909C;margin-top:4px}}
    .highlight{{color:#D32F2F;font-weight:700}}
    .highlight-green{{color:#2E7D32;font-weight:700}}
    table{{width:100%;border-collapse:collapse;margin:8px 0 16px;font-size:13px}}
    th{{background:#ECEFF1;padding:8px 10px;text-align:left;font-weight:600;border:1px solid #CFD8DC}}
    td{{padding:6px 10px;border:1px solid #ECEFF1}}
    tr:nth-child(even){{background:#FAFAFA}}
    .footer{{margin-top:30px;padding-top:16px;border-top:1px solid #CFD8DC;text-align:center;font-size:12px;color:#90A4AE}}
    .risk-danger{{color:#f44336}}
    .risk-warning{{color:#FF9800}}
    @media print{{
        body{{padding:0}}
        .no-print{{display:none}}
    }}
</style>
</head>
<body>
    <div class="header">
        <h1>📋 智能配载装载方案报告</h1>
        <div class="subtitle">方案编号: {_html_text(plan.plan_id)} | 生成时间: {_html_text(plan.create_time)}</div>
    </div>

    <h2>🚛 车辆信息</h2>
    <table>
        <tr><td><strong>车型</strong></td><td>{_html_text(vehicle.vehicle_type)}</td><td><strong>车牌</strong></td><td>{_html_text(vehicle.plate or '未绑定')}</td></tr>
        <tr><td><strong>货厢尺寸</strong></td><td>{vehicle.length}×{vehicle.width}×{vehicle.height} cm</td><td><strong>最大载重</strong></td><td><span class="highlight">{vehicle.max_weight} kg</span></td></tr>
        <tr><td><strong>货厢容积</strong></td><td>{round(vehicle.max_volume / 1e6, 2)} m³</td><td><strong>轴限重</strong></td><td><span class="highlight">{vehicle.axle_weight_limit} kg</span></td></tr>
    </table>

    <h2>📊 装载统计</h2>
    <div class="stats-grid">
        <div class="stat-card"><div class="value">{len(plan.placed_items)}</div><div class="label">已装货物(件)</div></div>
        <div class="stat-card"><div class="value">{plan.volume_utilization}%</div><div class="label">容积利用率</div></div>
        <div class="stat-card"><div class="value">{plan.total_weight:,.0f}</div><div class="label">总重量(kg)</div></div>
        <div class="stat-card"><div class="value">{plan.weight_utilization}%</div><div class="label">载重利用率</div></div>
    </div>{f'<p style="text-align:center;font-size:14px;margin-top:4px" class="highlight">⚠ 注意：{len(plan.unplaced_items)} 件货物未能装入车辆</p>' if plan.unplaced_items else ''}

    <h2>📐 分层装载详情</h2>
    <table>
        <thead><tr><th>层级</th><th>件数</th><th>总重量</th><th>重量占比</th></tr></thead>
        <tbody>{layer_util_rows}</tbody>
    </table>
    {layers_html}

    <h2>🧾 目的地分布</h2>
    <table>
        <thead><tr><th>目的地</th><th>件数</th><th>总重量</th><th>总体积</th></tr></thead>
        <tbody>{dest_rows}</tbody>
    </table>

    <h2>📦 货物类别分布</h2>
    <table>
        <thead><tr><th>类别</th><th>件数</th><th>总重量</th></tr></thead>
        <tbody>{cat_rows}</tbody>
    </table>

    <h2>🔄 装车顺序清单</h2>
    <table>
        <thead><tr><th>顺序</th><th>货物名称</th><th>目的地</th><th>重量</th><th>放置坐标</th></tr></thead>
        <tbody>{seq_rows}</tbody>
    </table>

    <h2>⚠️ 风险提示</h2>
    <table>
        <thead><tr><th>等级</th><th>描述</th><th>建议措施</th></tr></thead>
        <tbody>{risk_rows if risk_rows else '<tr><td colspan="3" style="color:#4CAF50">✅ 装载方案安全合规，未发现明显风险</td></tr>'}</tbody>
    </table>

    <div class="footer">
        <p>智能配载 Agent 决策辅助系统 | 本报告由系统自动生成 | {_html_text(plan.create_time)}</p>
    </div>
</body>
</html>"""

        # 插入费用明细（如果提供）
        if cost_data and distance_km > 0:
            cost_html = PDFReportGenerator._generate_cost_html(cost_data, distance_km)
            # 在 footer 之前插入
            html = html.replace(
                '<div class="footer">',
                cost_html + '\n    <div class="footer">'
            )

        return html

    @staticmethod
    def _generate_cost_html(cost_data: Dict, distance_km: float) -> str:
        """生成费用明细HTML段落"""
        cost_labels = {
            "base_fee": "基础出车费",
            "distance_fee": "里程运费",
            "fuel_surcharge": "燃油附加费",
            "highway_toll": "高速通行费",
            "load_fee": "装车费",
            "unload_fee": "卸车费",
            "overtime_fee": "超时等候费",
        }
        breakdown = cost_data.get("grand_breakdown", cost_data.get("breakdown", {}))
        grand_total = cost_data.get("grand_total", cost_data.get("total", 0))
        vehicle_count = cost_data.get("vehicle_count", 1)

        rows = ""
        for key, label in cost_labels.items():
            val = breakdown.get(key, 0)
            rows += f"<tr><td>{label}</td><td style='text-align:right'>¥{val:,.2f}</td></tr>"

        return f"""
    <h2>💰 运输费用明细</h2>
    <p style='font-size:12px;color:#90A4AE'>运输距离: {distance_km}km | {vehicle_count} 车</p>
    <table>
        <thead><tr><th>费用项目</th><th style='text-align:right'>金额(元)</th></tr></thead>
        <tbody>{rows}</tbody>
        <tfoot>
            <tr style='font-weight:700;font-size:16px;color:#E91E63'>
                <td>合计</td>
                <td style='text-align:right'>¥{grand_total:,.2f}</td>
            </tr>
        </tfoot>
    </table>
    <p style='font-size:10px;color:#90A4AE'>⚠ 费用为平台估算参考价，实际费用以运输服务商报价为准。</p>
"""

    # 默认PDF报告输出目录
    REPORTS_DIR = os.path.join(str(Path(__file__).resolve().parents[3]), "reports")

    @staticmethod
    def generate_pdf_file(
        plan: LoadingPlan, layer_data: Dict,
        output_dir: str = None, filename: str = None
    ) -> str:
        """
        使用 weasyprint 将报告 HTML 渲染为 PDF 文件，保存到磁盘。

        参数:
            plan: 装载方案
            layer_data: 分层数据
            output_dir: 输出目录（默认 ./reports/）
            filename: 文件名（不含扩展名，默认 "report_<plan_id>"）

        返回:
            生成的 PDF 文件绝对路径
        """
        try:
            from weasyprint import HTML
        except ImportError:
            raise ImportError(
                "请安装 weasyprint: pip install weasyprint"
            )

        if output_dir is None:
            output_dir = PDFReportGenerator.REPORTS_DIR
        os.makedirs(output_dir, exist_ok=True)

        if filename is None:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = f"report_{plan.plan_id}_{timestamp}"

        html_str = PDFReportGenerator.generate_report_html(plan, layer_data)
        pdf_path = os.path.join(output_dir, f"{filename}.pdf")

        HTML(string=html_str).write_pdf(pdf_path)

        return pdf_path

    @staticmethod
    def generate_report_json(plan: LoadingPlan, layer_data: Dict) -> Dict:
        """
        生成报表JSON数据（供前端渲染PDF使用）
        """
        vehicle = plan.vehicle

        dest_stats = defaultdict(lambda: {"count": 0, "weight": 0.0})
        for p in plan.placed_items:
            dest_stats[p.destination]["count"] += 1
            dest_stats[p.destination]["weight"] += p.weight

        return {
            "plan_id": plan.plan_id,
            "create_time": plan.create_time,
            "vehicle": {
                "type": vehicle.vehicle_type,
                "plate": vehicle.plate,
                "dimensions": f"{vehicle.length}×{vehicle.width}×{vehicle.height} cm",
                "max_weight": vehicle.max_weight,
                "volume_m3": round(vehicle.max_volume / 1e6, 2),
            },
            "stats": {
                "placed_items": len(plan.placed_items),
                "unplaced_items": len(plan.unplaced_items),
                "total_weight": round(plan.total_weight, 1),
                "volume_utilization": plan.volume_utilization,
                "weight_utilization": plan.weight_utilization,
            },
            "layers": layer_data.get("layers", []),
            "destinations": {
                dest: {"count": s["count"], "weight": round(s["weight"], 1)}
                for dest, s in dest_stats.items()
            },
            "risks": [
                {"level": r.level, "code": r.code, "message": r.message, "suggestion": r.suggestion}
                for r in plan.risks
            ],
            "load_sequence": [
                {
                    "seq": p.sequence_order,
                    "name": p.cargo_name,
                    "destination": p.destination,
                    "weight": p.weight,
                    "position": f"({p.x:.0f}, {p.y:.0f}, {p.z:.0f})",
                }
                for p in (plan.load_sequence or [])
            ],
        }
