# -*- coding: utf-8 -*-
"""
装载规则引擎 (Loading Rule Engine)
==================================
包含：非标准货物估方、企业货物数据标准化、冲突优先级解析、规则引擎核心。
"""

import math
import re
import uuid
from typing import List, Dict, Tuple, Optional

from .models import CargoItem, LoadingRule


# ============================================================
# 非标准货物估方模块
# ============================================================

class VolumeEstimator:
    """
    非标准货物估方模块
    对不规则形状货物进行体积估算，转换为等效长方体包装尺寸
    """

    SHAPE_RATIOS = {
        "标准长方体": {"length_ratio": 1.0, "width_ratio": 1.0, "height_ratio": 1.0, "desc": "直接使用长宽高"},
        "圆柱体":    {"length_ratio": 1.0, "width_ratio": 1.0, "height_ratio": 1.0, "desc": "直径=D, 等效长=宽=D, 高=H, 体积=πr²H, 间隙率约21%"},
        "球体":      {"length_ratio": 1.0, "width_ratio": 1.0, "height_ratio": 1.0, "desc": "直径=D, 等效正方体边长=D, 间隙率约48%"},
        "软袋":      {"length_ratio": 0.85, "width_ratio": 0.85, "height_ratio": 0.7, "desc": "可压缩, 等效尺寸按自然状态70%~85%估算"},
        "不规则形状": {"length_ratio": 1.15, "width_ratio": 1.15, "height_ratio": 1.1, "desc": "按外接长方体加10%~15%余量"},
        "托盘货物":   {"length_ratio": 1.05, "width_ratio": 1.05, "height_ratio": 1.0, "desc": "含托盘高度, 长宽含5%叉车操作余量"},
        "长条状":     {"length_ratio": 1.0, "width_ratio": 1.15, "height_ratio": 1.15, "desc": "长度不变, 宽高增加15%固定间隙"},
        "锥形":       {"length_ratio": 1.1, "width_ratio": 1.1, "height_ratio": 1.0, "desc": "按最大截面加10%余量"},
    }

    @classmethod
    def estimate(cls, item_desc: Dict) -> Dict:
        """
        对非标准货物进行估方
        输入: {"shape": "圆柱体", "length": 80, "width": 80, "height": 120, "weight": 50, "name": "..."}
        返回: 估算结果
        """
        shape = item_desc.get("shape", "标准长方体")
        ratios = cls.SHAPE_RATIOS.get(shape, cls.SHAPE_RATIOS["标准长方体"])

        raw_l = float(item_desc.get("length", 0))
        raw_w = float(item_desc.get("width", 0))
        raw_h = float(item_desc.get("height", 0))
        raw_weight = float(item_desc.get("weight", 0))

        eff_length = max(raw_l * ratios["length_ratio"], 1)
        eff_width = max(raw_w * ratios["width_ratio"], 1)
        eff_height = max(raw_h * ratios["height_ratio"], 1)

        raw_volume = 0
        if shape == "圆柱体":
            raw_volume = math.pi * (raw_w / 2) ** 2 * raw_h
        elif shape == "球体":
            raw_volume = 4 / 3 * math.pi * (raw_l / 2) ** 3
        else:
            raw_volume = raw_l * raw_w * raw_h

        eff_volume = eff_length * eff_width * eff_height

        return {
            "shape": shape,
            "shape_desc": ratios["desc"],
            "raw_dimensions": {"length": raw_l, "width": raw_w, "height": raw_h},
            "raw_volume_cm3": round(raw_volume, 1),
            "raw_volume_m3": round(raw_volume / 1e6, 3),
            "effective_length": round(eff_length, 1),
            "effective_width": round(eff_width, 1),
            "effective_height": round(eff_height, 1),
            "effective_volume_cm3": round(eff_volume, 1),
            "effective_volume_m3": round(eff_volume / 1e6, 3),
            "gap_rate": round((1 - raw_volume / eff_volume) * 100, 1) if eff_volume > 0 else 0,
            "density_kg_m3": round(raw_weight / (eff_volume / 1e6), 1) if eff_volume > 0 else 0,
            "loading_advice": cls._get_loading_advice(shape),
            "is_stackable": shape in ["标准长方体", "托盘货物", "软袋"],
            "need_custom_fix": shape in ["不规则形状", "圆柱体", "球体"],
        }

    @classmethod
    def _get_loading_advice(cls, shape: str) -> str:
        advice = {
            "圆柱体": "建议竖直放置，底部加防滑垫或楔块固定。多桶并排时用绑带捆扎，顶部不可堆放重物",
            "球体": "必须使用支架或凹槽底座固定，不可直接堆放。建议用木框架或专用球架运输",
            "软袋": "可堆叠但需注意下层承重。建议交错码放增加稳定性，顶部用网兜或绑带覆盖",
            "不规则形状": "优先放置在车厢角落或侧边空隙。需使用气囊、泡沫填充间隙，确保不移动",
            "托盘货物": "标准托盘可直接叉车装卸，建议紧密排列减少间隙。注意托盘承重和货物重心",
            "长条状": "沿车厢长度方向放置，两端需有支撑。多层摆放时层间需加垫木，防止滚动",
            "锥形": "大小头交替放置以减少空间浪费，或小头朝上竖直放置。底部需有稳定支撑",
        }
        return advice.get(shape, "按标准长方体处理，底部平稳放置即可")


# ============================================================
# 企业货物数据标准化模块
# ============================================================

class CargoDataStandardizer:
    """
    企业货物数据标准化模块
    支持从不同企业ERP/WMS系统的非标准格式中提取并标准化货物数据
    """

    FIELD_MAP = {
        "name": ["name", "名称", "货物名称", "产品名称", "品名", "product_name", "goods_name", "item_name", "货名", "物料名称"],
        "length": ["length", "长", "长度", "L", "len", "货长", "外长"],
        "width": ["width", "宽", "宽度", "W", "货宽", "外宽"],
        "height": ["height", "高", "高度", "H", "货高", "外高"],
        "weight": ["weight", "重量", "kg", "公斤", "毛重", "单重", "net_weight", "gross_weight"],
        "quantity": ["quantity", "数量", "件数", "qty", "count", "num", "箱数", "个数"],
        "destination": ["destination", "目的地", "卸货地", "收货地", "delivery", "to", "送达地址", "卸货点"],
        "category": ["category", "类别", "类型", "货物类别", "type", "分类", "货类"],
    }

    CATEGORY_KEYWORDS = {
        "易碎品": ["玻璃", "陶瓷", "精密", "仪器", "电视", "屏幕", "显示器", "电脑", "手机", "灯具", "镜", "工艺品", "酒"],
        "重型货物": ["钢材", "石材", "水泥", "机械", "设备", "金属", "瓷砖", "大理石", "铁", "铝", "铜"],
        "液体": ["饮料", "水", "油", "液体", "酒", "酱油", "醋", "牛奶", "化工液体", "桶装水"],
        "危险品": ["易燃", "爆炸", "腐蚀", "毒", "放射性", "压缩气体", "氢气", "氧气", "汽油", "柴油", "酒精", "油漆"],
    }

    @classmethod
    def standardize_csv_data(cls, rows: List[Dict]) -> Tuple[List[Dict], List[str]]:
        """标准化CSV导入的货物数据，返回: (标准化后的货物列表, 警告信息列表)"""
        warnings = []
        standardized = []
        field_mapping = {}
        if rows:
            header_keys = list(rows[0].keys())
            for std_field, aliases in cls.FIELD_MAP.items():
                for alias in aliases:
                    for hk in header_keys:
                        if hk.strip() == alias or hk.strip().lower() == alias.lower():
                            field_mapping[std_field] = hk
                            break
                    if std_field in field_mapping:
                        break

        missing_fields = [f for f in ["name", "length", "width", "height", "weight"] if f not in field_mapping]
        if missing_fields:
            warnings.append(f"缺少关键字段映射: {', '.join(missing_fields)}，将使用默认值")

        for i, row in enumerate(rows):
            item = cls._parse_single_row(row, field_mapping, i, warnings)
            if item:
                standardized.append(item)

        return standardized, warnings

    @classmethod
    def _parse_single_row(cls, row: Dict, mapping: Dict, idx: int, warnings: List) -> Optional[Dict]:
        def get_val(field, default=""):
            key = mapping.get(field)
            if key and key in row:
                return row[key]
            for alias in cls.FIELD_MAP.get(field, []):
                if alias in row:
                    return row[alias]
            return default

        name = str(get_val("name", f"未命名_{idx + 1}")).strip()
        if not name or name == "":
            name = f"未知货物_{idx + 1}"

        try:
            item = {
                "id": f"C_{uuid.uuid4().hex[:6]}",
                "name": name,
                "length": cls._parse_number(get_val("length", 0)),
                "width": cls._parse_number(get_val("width", 0)),
                "height": cls._parse_number(get_val("height", 0)),
                "weight": cls._parse_number(get_val("weight", 0)),
                "quantity": int(cls._parse_number(get_val("quantity", 1)) or 1),
                "destination": str(get_val("destination", "默认目的地")).strip() or "默认目的地",
                "destination_seq": 0,
                "category": cls._auto_detect_category(name, str(get_val("category", ""))),
                "is_stackable": True,
                "max_stack_weight": 9999.0,
                "is_rotatable": True,
                "priority": 2,
                "shape": "标准长方体",
                "remark": f"来源行{idx + 1}: {str(row)[:100]}",
            }
            if item["weight"] <= 0 or item["length"] <= 0:
                warnings.append(f"第{idx + 1}行 '{name}' 尺寸/重量数据异常，已跳过")
                return None
            return item
        except Exception as e:
            warnings.append(f"第{idx + 1}行解析异常: {e}")
            return None

    @classmethod
    def _auto_detect_category(cls, name: str, provided_category: str) -> str:
        if provided_category and provided_category.strip() and provided_category.strip() != "普通货物":
            return provided_category.strip()
        for cat, keywords in cls.CATEGORY_KEYWORDS.items():
            for kw in keywords:
                if kw in name:
                    return cat
        return "普通货物"

    @classmethod
    def _parse_number(cls, val) -> float:
        if val is None:
            return 0.0
        if isinstance(val, (int, float)):
            return float(val)
        val = str(val).strip().replace(" ", "")
        if val == "" or val == "-":
            return 0.0
        for unit in ["cm", "mm", "m", "kg", "公斤", "千克", "克", "吨", "t", "g"]:
            if val.endswith(unit):
                val = val[:-len(unit)]
                break
        try:
            return float(val)
        except:
            return 0.0

    @classmethod
    def standardize_text_data(cls, text: str) -> List[Dict]:
        """
        从自然语言文本中提取货物数据
        支持格式: "冰箱 80x65x180cm 75kg 4台 目的地北京"
        """
        items = []
        lines = [l.strip() for l in text.strip().split("\n") if l.strip()]
        for line in lines:
            if ":" in line or "：" in line:
                item = cls._parse_kv_line(line)
            else:
                item = cls._parse_free_text_line(line)
            if item:
                items.append(item)
        return items

    @classmethod
    def _parse_kv_line(cls, line: str) -> Optional[Dict]:
        data = {}
        line = line.replace("：", ":").replace("，", ",")
        parts = line.split(",")
        for part in parts:
            part = part.strip()
            if ":" in part:
                key, val = part.split(":", 1)
                data[key.strip().lower()] = val.strip()
        if not data:
            return None
        return {
            "id": f"C_{uuid.uuid4().hex[:6]}",
            "name": data.get("名称", data.get("name", data.get("货物", "未知货物"))),
            "length": cls._parse_number(data.get("长", data.get("length", data.get("l", 0)))),
            "width": cls._parse_number(data.get("宽", data.get("width", data.get("w", 0)))),
            "height": cls._parse_number(data.get("高", data.get("height", data.get("h", 0)))),
            "weight": cls._parse_number(data.get("重量", data.get("weight", data.get("重", 0)))),
            "quantity": int(cls._parse_number(data.get("数量", data.get("quantity", data.get("件", 1)))) or 1),
            "destination": data.get("目的地", data.get("destination", data.get("到", "默认目的地"))),
            "destination_seq": 0,
            "category": cls._auto_detect_category(data.get("名称", data.get("name", "")), data.get("类别", data.get("category", ""))),
            "is_stackable": True,
            "max_stack_weight": 9999.0,
            "is_rotatable": True,
            "priority": 2,
            "shape": "标准长方体",
            "remark": "从文本解析",
        }

    @classmethod
    def _parse_free_text_line(cls, line: str) -> Optional[Dict]:
        """解析自由文本格式: 名称 80x65x180cm 75kg 4台"""
        size_match = re.search(r'(\d+)\s*[xX×]\s*(\d+)\s*[xX×]\s*(\d+)\s*(?:cm|厘米|cm)?', line)
        if not size_match:
            return None
        l, w, h = map(float, size_match.groups())
        rest = line[:size_match.start()] + " " + line[size_match.end():]
        weight_match = re.search(r'(\d+(?:\.\d+)?)\s*(?:kg|公斤|千克)', rest)
        weight = float(weight_match.group(1)) if weight_match else 0.0
        qty_match = re.search(r'(\d+)\s*(?:台|件|个|箱|套|包)', rest)
        quantity = int(qty_match.group(1)) if qty_match else 1
        name_part = line[:size_match.start()].strip() if size_match.start() > 0 else "未知货物"
        name = re.split(r'[\d,\s]+', name_part)[0].strip() or "未知货物"
        dest_match = re.search(r'(?:目的地|到|送达)[:：]?\s*(\S+)', rest)
        destination = dest_match.group(1) if dest_match else "默认目的地"

        return {
            "id": f"C_{uuid.uuid4().hex[:6]}",
            "name": name,
            "length": l,
            "width": w,
            "height": h,
            "weight": weight,
            "quantity": quantity,
            "destination": destination,
            "destination_seq": 0,
            "category": cls._auto_detect_category(name, ""),
            "is_stackable": True,
            "max_stack_weight": 9999.0,
            "is_rotatable": True,
            "priority": 2,
            "shape": "标准长方体",
            "remark": "从自由文本解析",
        }


# ============================================================
# 冲突优先级解析器
# ============================================================

class ConflictResolver:
    """
    装货排车冲突优先级解析器
    当多种规则对同一货物产生不同排序建议时，按优先级链裁决
    """

    CONFLICT_PRIORITY = {
        "HAZARDOUS": 0,
        "FRAGILE": 1,
        "LIQUID": 2,
        "DESTINATION": 3,
        "WEIGHT": 4,
        "BALANCE": 5,
        "AXLE": 6,
        "SIZE": 7,
        "SECURE": 8,
        "DESTINATION_GROUP": 9,
        "DEFAULT": 10,
    }

    @classmethod
    def resolve(cls, item_a: CargoItem, item_b: CargoItem, rule_context: Dict) -> int:
        """
        比较两个货物在冲突时的装载先后顺序
        返回: -1 表示 A 先装, 1 表示 B 先装, 0 表示无差异
        """
        # 1. 危险品永远最后装
        a_hazard = 1 if item_a.category == "危险品" else 0
        b_hazard = 1 if item_b.category == "危险品" else 0
        if a_hazard != b_hazard:
            return 1 if a_hazard else -1

        # 2. 易碎品后装
        a_fragile = 1 if item_a.category == "易碎品" else 0
        b_fragile = 1 if item_b.category == "易碎品" else 0
        if a_fragile != b_fragile:
            return 1 if a_fragile else -1

        # 3. 目的地LIFO（后卸先装）
        if item_a.destination_seq != item_b.destination_seq:
            return -1 if item_a.destination_seq > item_b.destination_seq else 1

        # 4. 重量优先（密度大的先装）
        density_a = item_a.weight / max(item_a.volume, 1)
        density_b = item_b.weight / max(item_b.volume, 1)
        if abs(density_a - density_b) > 0.1:
            return -1 if density_a > density_b else 1

        # 5. 液体货物后装
        a_liquid = 1 if item_a.category == "液体" else 0
        b_liquid = 1 if item_b.category == "液体" else 0
        if a_liquid != b_liquid:
            return 1 if a_liquid else -1

        # 6. 体积大先装
        if abs(item_a.volume - item_b.volume) > 10000:
            return -1 if item_a.volume > item_b.volume else 1

        # 7. 高优先级先装
        if item_a.priority != item_b.priority:
            return -1 if item_a.priority > item_b.priority else 1

        return 0

    @classmethod
    def get_priority_chain(cls) -> List[Dict]:
        """获取冲突优先级链说明"""
        chain = sorted(cls.CONFLICT_PRIORITY.items(), key=lambda x: x[1])
        return [
            {"rank": i + 1, "rule_type": rt, "desc": rt}
            for i, (rt, _) in enumerate(chain)
        ]


# ============================================================
# 规则引擎核心
# ============================================================

class RuleEngine:
    """装载规则引擎 - 管理并执行所有装载规则"""

    def __init__(self):
        self.rules: List[LoadingRule] = []
        self._init_default_rules()

    def _init_default_rules(self):
        """初始化默认装载规则库"""
        default_rules = [
            LoadingRule(
                id="RULE_001", name="目的地LIFO规则", rule_type="SEQUENCE",
                description="后卸目的地货物先装（装车顺序与卸货顺序相反），确保先卸的货物在车厢外侧，避免倒箱",
                priority=10, enabled=True,
            ),
            LoadingRule(
                id="RULE_002", name="重不压轻规则", rule_type="WEIGHT",
                description="重型货物放在下层底部，轻型货物放在上层，防止压坏轻货",
                priority=9, enabled=True,
            ),
            LoadingRule(
                id="RULE_003", name="重心平衡规则", rule_type="BALANCE",
                description="确保车辆左右重量分布均匀，重心尽可能低，重心高度不超过车厢高度的60%",
                priority=8, enabled=True,
                params={"max_cg_height_ratio": 0.6, "max_side_imbalance_ratio": 0.15},
            ),
            LoadingRule(
                id="RULE_004", name="易碎品上层规则", rule_type="FRAGILE",
                description="易碎品放置在最上层，避免被其他货物挤压，不可堆叠重物",
                priority=7, enabled=True,
            ),
            LoadingRule(
                id="RULE_005", name="轴重分布规则", rule_type="AXLE",
                description="重量沿车辆长度方向均匀分布，避免单轴超载",
                priority=6, enabled=True,
            ),
            LoadingRule(
                id="RULE_006", name="同目的地集中规则", rule_type="DESTINATION",
                description="同一目的地的货物尽量集中放置，方便卸货清点",
                priority=5, enabled=True,
            ),
            LoadingRule(
                id="RULE_007", name="液体直立规则", rule_type="LIQUID",
                description="液体货物必须直立放置，不可倒置或侧放",
                priority=4, enabled=True,
            ),
            LoadingRule(
                id="RULE_008", name="危险品隔离规则", rule_type="HAZARDOUS",
                description="危险品需与其他货物保持安全距离，放置在通风位置",
                priority=3, enabled=True,
            ),
            LoadingRule(
                id="RULE_009", name="大件先装规则", rule_type="SIZE",
                description="体积大的货物优先装载，小件填充剩余空间，提高空间利用率",
                priority=2, enabled=True,
            ),
            LoadingRule(
                id="RULE_010", name="货物固定约束规则", rule_type="SECURE",
                description="装载后需要对货物进行必要的固定约束，防止运输途中移动",
                priority=1, enabled=True,
            ),
        ]
        self.rules = default_rules

    def get_rules(self) -> List[Dict]:
        """获取所有规则列表"""
        return [
            {
                "id": r.id, "name": r.name, "rule_type": r.rule_type,
                "description": r.description, "enabled": r.enabled,
                "priority": r.priority, "params": r.params,
            }
            for r in self.rules
        ]

    def update_rule(self, rule_id: str, enabled: bool) -> bool:
        """启用/禁用某条规则"""
        for rule in self.rules:
            if rule.id == rule_id:
                rule.enabled = enabled
                return True
        return False

    def get_enabled_rules(self) -> List[LoadingRule]:
        """获取已启用的规则，按优先级降序"""
        return sorted(
            [r for r in self.rules if r.enabled],
            key=lambda x: x.priority,
            reverse=True,
        )

    def get_disabled_rule_ids(self) -> List[str]:
        """获取已禁用的规则ID"""
        return [r.id for r in self.rules if not r.enabled]
