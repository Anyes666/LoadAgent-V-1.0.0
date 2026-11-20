# -*- coding: utf-8 -*-
"""
通用智能数据导入引擎 (Universal Smart Importer)
===============================================
自动识别任意格式的货物数据，无需关心字段名、分隔符、编码等细节。

支持格式:
- JSON 数组/对象
- CSV (逗号/分号分隔，有/无表头)
- TSV (制表符分隔)
- Excel (.xlsx/.xls)
- Markdown 表格
- 自由文本 (名称 尺寸 重量 数量)
- 键值对列表 (名称:xxx, 长:80, ...)
- 混合格式 (自动拆分为最可能的格式)

核心能力:
- 格式自动检测
- 列含义智能推断 (基于表头模糊匹配 + 数据值特征分析)
- 缺失字段容错填充
- 返回置信度评分
"""

import io
import re
import json
import csv
import uuid
import math
from typing import List, Dict, Tuple, Optional, Any
from collections import Counter


class UniversalImporter:
    """通用智能导入器：输入任意文本/文件，输出标准化的货物数据列表"""

    # ---- 城市关键词 (用于识别目的地列) ----
    CITY_KEYWORDS = [
        "北京", "上海", "广州", "深圳", "杭州", "南京", "成都", "武汉", "重庆",
        "天津", "西安", "苏州", "郑州", "长沙", "东莞", "青岛", "沈阳", "宁波",
        "昆明", "合肥", "佛山", "福州", "厦门", "济南", "大连", "无锡", "温州",
        "石家庄", "哈尔滨", "泉州", "南宁", "长春", "南昌", "贵阳", "太原", "烟台",
        "嘉兴", "南通", "金华", "珠海", "惠州", "徐州", "海口", "乌鲁木齐", "兰州",
        "朝阳", "海淀", "丰台", "东城", "西城", "通州", "大兴", "昌平", "顺义",
        "浦东", "黄浦", "徐汇", "静安", "天河", "南山", "福田", "罗湖", "宝安",
        "朝阳区", "海淀区", "丰台区", "通州区", "大兴区", "浦东新区", "天河区",
    ]

    # ---- 货物类别关键词 ----
    CATEGORY_KEYWORDS = {
        "易碎品": ["玻璃", "陶瓷", "精密", "仪器", "电视", "屏幕", "显示器", "电脑", "手机", "灯具", "镜", "工艺品", "酒", "显屏"],
        "重型货物": ["钢材", "石材", "水泥", "机械", "设备", "金属", "瓷砖", "大理石", "铁", "铝", "铜", "发动机", "电机"],
        "液体": ["饮料", "水", "油", "液体", "酒", "酱油", "醋", "牛奶", "化工液体", "桶装水", "矿泉水"],
        "危险品": ["易燃", "爆炸", "腐蚀", "毒", "放射性", "压缩气体", "汽油", "柴油", "酒精", "油漆", "化学品"],
    }

    # ---- 字段别名库 (模糊匹配) ----
    FIELD_ALIASES = {
        "name": ["name", "名称", "货物名称", "产品名称", "品名", "product_name", "goods_name", "item_name", "货名", "物料名称", "产品", "商品", "货物", "物料"],
        "length": ["length", "长", "长度", "L", "len", "货长", "外长", "l(cm)", "长(cm)", "长度cm"],
        "width": ["width", "宽", "宽度", "W", "货宽", "外宽", "w(cm)", "宽(cm)", "宽度cm"],
        "height": ["height", "高", "高度", "H", "货高", "外高", "h(cm)", "高(cm)", "高度cm"],
        "weight": ["weight", "重量", "kg", "公斤", "毛重", "单重", "net_weight", "gross_weight", "重", "重量kg", "重量(kg)"],
        "quantity": ["quantity", "数量", "件数", "qty", "count", "num", "箱数", "个数", "台数", "数量(件)"],
        "destination": ["destination", "目的地", "卸货地", "收货地", "delivery", "to", "送达地址", "卸货点", "收货地址", "地址", "送达"],
        "destination_seq": ["unload_seq", "卸货顺序", "卸货序号", "destination_seq", "delivery_seq", "卸货次序"],
        "category": ["category", "类别", "类型", "货物类别", "type", "分类", "货类", "品类"],
        "destination_seq": ["unload_seq", "卸货顺序", "卸货序号", "delivery_seq", "stop_seq", "route_seq", "卸货排序", "停靠顺序"],
    }

    @classmethod
    def import_any(cls, raw_input: Any, filename: str = None) -> Dict:
        """
        主入口：导入任意格式数据

        参数:
            raw_input: 字符串、bytes、或可迭代的行列表
            filename: 原始文件名（用于判断格式，可选）

        返回:
            {
                "success": True/False,
                "items": [...],           # 标准化后的货物数据列表
                "format_detected": "json", # 检测到的格式
                "warnings": [...],         # 警告信息
                "confidence": 0.95,        # 整体置信度
                "field_mapping": {...},    # 字段映射关系
                "stats": {...},            # 统计信息
            }
        """
        warnings = []
        items = []
        format_detected = "unknown"

        # 处理 bytes
        if isinstance(raw_input, bytes):
            try:
                raw_input = raw_input.decode("utf-8")
            except UnicodeDecodeError:
                try:
                    raw_input = raw_input.decode("gbk")
                except UnicodeDecodeError:
                    raw_input = raw_input.decode("latin-1")

        # 处理文件路径或文件对象
        if isinstance(raw_input, str) and len(raw_input) < 500 and (
            raw_input.endswith((".csv", ".tsv", ".txt", ".json", ".xlsx", ".xls"))
        ):
            # 看起来像文件路径，尝试作为路径读取
            pass  # 作为普通文本处理

        text = raw_input if isinstance(raw_input, str) else str(raw_input)

        # 1) 尝试 JSON
        items, fmt = cls._try_json(text)
        if items:
            format_detected = fmt
        else:
            # 2) 尝试 Markdown 表格
            items, fmt = cls._try_markdown_table(text)
            if items:
                format_detected = fmt
            else:
                # 3) 尝试 Excel (需要文件路径)
                if filename and filename.endswith((".xlsx", ".xls")):
                    items, fmt = cls._try_excel(raw_input, filename, warnings)
                    if items:
                        format_detected = fmt

                if not items:
                    # 4) 尝试键值对 (在 CSV/TSV 之前，因为 KV 常含逗号)
                    items, fmt = cls._try_key_value(text)
                    if items:
                        format_detected = fmt
                    else:
                        # 5) 尝试 TSV
                        items, fmt = cls._try_dsv(text, "\t")
                        if items:
                            format_detected = fmt
                        else:
                            # 6) 尝试 CSV
                            items, fmt = cls._try_dsv(text, ",")
                            if items:
                                format_detected = fmt
                            else:
                                # 7) 尝试分号分隔
                                items, fmt = cls._try_dsv(text, ";")
                                if items:
                                    format_detected = fmt
                                else:
                                    # 8) 尝试自由文本
                                    items, fmt = cls._try_free_text(text)
                                    if items:
                                        format_detected = fmt

        # 后处理：标准化 + 类别自动检测
        confidence = 1.0
        final_items = []
        for item in items:
            std = cls._standardize_item(item, warnings)
            if std:
                final_items.append(std)

        if not final_items:
            return {
                "success": False,
                "items": [],
                "format_detected": format_detected,
                "warnings": warnings + ["无法从输入中解析出有效货物数据"],
                "confidence": 0.0,
                "field_mapping": {},
                "stats": {},
            }

        # 计算统计
        total_volume = sum(
            i.get("length", 0) * i.get("width", 0) * i.get("height", 0)
            for i in final_items
        )
        total_weight = sum(i.get("weight", 0) * i.get("quantity", 1) for i in final_items)

        return {
            "success": True,
            "items": final_items,
            "format_detected": format_detected,
            "warnings": warnings,
            "confidence": round(confidence, 2),
            "field_mapping": cls._describe_mapping(final_items[0]) if final_items else {},
            "stats": {
                "total_types": len(final_items),
                "total_pieces": sum(i.get("quantity", 1) for i in final_items),
                "total_volume_m3": round(total_volume / 1e6, 3),
                "total_weight_kg": round(total_weight, 1),
            },
        }

    # ================================================================
    # 格式检测器
    # ================================================================

    @classmethod
    def _try_json(cls, text: str) -> Tuple[List[Dict], str]:
        """尝试解析 JSON"""
        text = text.strip()
        if not (text.startswith("[") or text.startswith("{")):
            return [], ""
        try:
            data = json.loads(text)
            if isinstance(data, dict):
                # 尝试找到数组字段
                for key in data:
                    if isinstance(data[key], list) and len(data[key]) > 0:
                        data = data[key]
                        break
                else:
                    data = [data]
            if isinstance(data, list) and len(data) > 0:
                if all(isinstance(d, dict) for d in data):
                    return data, "json"
        except (json.JSONDecodeError, ValueError):
            pass
        return [], ""

    @classmethod
    def _try_markdown_table(cls, text: str) -> Tuple[List[Dict], str]:
        """尝试解析 Markdown 表格"""
        lines = text.strip().split("\n")
        # 找含有 | 的行
        pipe_lines = [l for l in lines if "|" in l]
        if len(pipe_lines) < 2:
            return [], ""

        # 检查是否有分隔行 (|---|---|)
        has_separator = any(re.match(r"^\s*\|?\s*[-:]+\s*(\|\s*[-:]+\s*)+\|?\s*$", l) for l in pipe_lines)
        if not has_separator:
            return [], ""

        # 提取表头和数据行
        header_line = None
        data_lines = []
        found_sep = False
        for l in pipe_lines:
            if not found_sep:
                if re.match(r"^\s*\|?\s*[-:]+\s*(\|\s*[-:]+\s*)+\|?\s*$", l):
                    found_sep = True
                else:
                    header_line = l
            else:
                data_lines.append(l)

        if not header_line or not data_lines:
            return [], ""

        headers = [h.strip() for h in header_line.strip().strip("|").split("|")]
        rows = []
        for dl in data_lines:
            cells = [c.strip() for c in dl.strip().strip("|").split("|")]
            if len(cells) == len(headers):
                row = dict(zip(headers, cells))
                rows.append(row)

        if not rows:
            return [], ""

        return cls._infer_and_parse_rows(headers, rows), "markdown_table"

    @classmethod
    def _try_dsv(cls, text: str, delimiter: str) -> Tuple[List[Dict], str]:
        """尝试解析分隔符文本 (CSV/TSV)"""
        text = text.strip()
        if not text:
            return [], ""

        # 检查是否有足够的 delimiter
        lines = text.split("\n")
        if len(lines) < 1:
            return [], ""

        # 检查第一行是否包含 delimiter
        first_line_delim_count = lines[0].count(delimiter)
        if first_line_delim_count < 1:
            return [], ""

        # 确保大多数行有相同数量的分隔符
        delim_counts = [l.count(delimiter) for l in lines if l.strip()]
        if not delim_counts:
            return [], ""
        most_common = Counter(delim_counts).most_common(1)[0][0]
        consistent_lines = sum(1 for c in delim_counts if c == most_common)

        if consistent_lines < max(1, len(delim_counts) * 0.5):
            return [], ""

        # 解析
        try:
            reader = csv.reader(io.StringIO(text), delimiter=delimiter)
            rows_list = list(reader)
        except Exception:
            return [], ""

        if len(rows_list) < 2:
            # 只有一行，尝试作为无表头数据处理
            if len(rows_list) == 1 and len(rows_list[0]) >= 4:
                # 尝试作为自由文本行
                return [], ""

        # 判断第一行是表头还是数据
        first_row = [c.strip() for c in rows_list[0]]
        header_score = cls._is_header_row(first_row)
        data_rows = rows_list[1:] if header_score >= 0.3 else rows_list
        headers = first_row if header_score >= 0.3 else [f"列{i + 1}" for i in range(len(first_row))]

        # 转为 dict 列表
        dict_rows = []
        for row in data_rows:
            if len(row) < 2:
                continue
            # 补齐不足的列
            while len(row) < len(headers):
                row.append("")
            d = {}
            for i, h in enumerate(headers):
                if i < len(row):
                    d[h] = row[i].strip()
            dict_rows.append(d)

        if not dict_rows:
            return [], ""

        fmt_name = "tsv" if delimiter == "\t" else ("csv_semicolon" if delimiter == ";" else "csv")
        return cls._infer_and_parse_rows(headers, dict_rows), fmt_name

    @classmethod
    def _try_free_text(cls, text: str) -> Tuple[List[Dict], str]:
        """尝试解析自由文本：名称 80x65x180cm 75kg 4台"""
        lines = [l.strip() for l in text.strip().split("\n") if l.strip()]
        items = []
        for line in lines:
            item = cls._parse_free_text_line(line)
            if item:
                items.append(item)
        return items, "free_text" if items else ""

    @classmethod
    def _try_key_value(cls, text: str) -> Tuple[List[Dict], str]:
        """尝试解析键值对列表 - 每行一个或多个记录，支持逗号/分号分隔"""
        lines = [l.strip() for l in text.strip().split("\n") if l.strip()]
        if not lines:
            return [], ""

        # 键值对的起始键名（用于检测新记录）
        record_keys = {"名称", "name", "货物名称", "产品", "product", "item"}

        # 将所有行展开为扁平的 key:value 片段列表
        all_kv_fragments = []
        for line in lines:
            line = line.replace("：", ":").replace("＝", "=").replace("，", ",")
            # 分行内逗号/分号拆分为片段
            fragments = re.split(r'[,;，；]\s*', line)
            for frag in fragments:
                frag = frag.strip()
                if frag and (":" in frag or "=" in frag):
                    all_kv_fragments.append(frag)

        if len(all_kv_fragments) < 3:  # 至少需要3个键值对
            return [], ""

        # 按记录起始键将片段拆分为多个记录
        records_frags = []
        current = []
        for frag in all_kv_fragments:
            sep = ":" if ":" in frag else "="
            key = frag.split(sep, 1)[0].strip().lower()
            if key in record_keys and current:
                records_frags.append(current)
                current = []
            current.append(frag)
        if current:
            records_frags.append(current)

        # 将每个记录的片段转为 dict
        items = []
        for rf in records_frags:
            data = {}
            for frag in rf:
                sep = ":" if ":" in frag else "="
                if sep in frag:
                    k, v = frag.split(sep, 1)
                    data[k.strip().lower()] = v.strip()
            if data:
                items.append(data)

        if not items:
            return [], ""

        # 映射为标准格式
        result = []
        for raw in items:
            mapped = cls._map_by_aliases(raw)
            if mapped:
                result.append(mapped)
        return result, "key_value" if result else ""

    @classmethod
    def _try_excel(cls, raw_input, filename: str, warnings: List[str]) -> Tuple[List[Dict], str]:
        """尝试解析 Excel 文件"""
        try:
            import openpyxl
        except ImportError:
            warnings.append("openpyxl 未安装，无法读取 .xlsx 文件。请运行: pip install openpyxl")
            return [], ""

        try:
            if isinstance(raw_input, bytes):
                wb = openpyxl.load_workbook(io.BytesIO(raw_input), read_only=True, data_only=True)
            elif isinstance(raw_input, str) and len(raw_input) < 500:
                wb = openpyxl.load_workbook(raw_input, read_only=True, data_only=True)
            else:
                return [], ""
        except Exception as e:
            warnings.append(f"Excel 读取失败: {e}")
            return [], ""

        ws = wb.active
        rows_list = []
        for row in ws.iter_rows(values_only=True):
            rows_list.append([str(c) if c is not None else "" for c in row])
        wb.close()

        if len(rows_list) < 2:
            return [], ""

        first_row = [c.strip() for c in rows_list[0]]
        header_score = cls._is_header_row(first_row)
        data_rows = rows_list[1:] if header_score >= 0.3 else rows_list
        headers = first_row if header_score >= 0.3 else [f"列{i + 1}" for i in range(len(first_row))]

        dict_rows = []
        for row in data_rows:
            d = {}
            for i, h in enumerate(headers):
                d[h] = row[i].strip() if i < len(row) else ""
            dict_rows.append(d)

        return cls._infer_and_parse_rows(headers, dict_rows), "excel"

    # ================================================================
    # 智能列推断
    # ================================================================

    @classmethod
    def _is_header_row(cls, cells: List[str]) -> float:
        """判断一行是否为表头（返回 0~1 的置信度）"""
        if not cells:
            return 0.0
        score = 0
        for c in cells:
            c = c.strip()
            if not c:
                continue
            # 纯数字 → 很可能是数据
            if re.match(r"^\d+(\.\d+)?$", c):
                score -= 0.5
            # 含有中文 → 可能是表头
            elif re.search(r"[\u4e00-\u9fff]", c):
                score += 0.3
            # 全英文短词 → 像是表头
            elif re.match(r"^[a-zA-Z_]{2,30}$", c):
                score += 0.4
            # 含单位关键词 → 大概率表头
            if any(kw in c.lower() for kw in ["cm", "kg", "mm", "m³", "m3", "名称", "数量", "重量", "尺寸", "length", "width", "height", "weight", "name"]):
                score += 0.3
        # 多数列为非数字 → 表头特征很强
        non_numeric = sum(1 for c in cells if not re.match(r"^\d+(\.\d+)?$", c.strip()))
        if non_numeric >= len(cells) * 0.6:
            score += 0.2
        return min(max(score / max(len(cells), 1), 0.0), 1.0)

    @classmethod
    def _infer_column_meaning(cls, header: str, sample_values: List[str]) -> Dict:
        """
        智能推断列的语义含义

        返回: {"field": "length", "confidence": 0.92, "reason": "..."}
        或 {"field": None, "confidence": 0.0}
        """
        header_lower = header.strip().lower()

        # 1) 表头名称精确/模糊匹配
        for field, aliases in cls.FIELD_ALIASES.items():
            for alias in aliases:
                if header_lower == alias.lower():
                    return {"field": field, "confidence": 0.98, "reason": f"表头精确匹配 '{alias}'"}
            # 模糊匹配：只对长度 >= 3 的别名做包含匹配
            for alias in aliases:
                if len(alias) >= 3:
                    if alias.lower() in header_lower or header_lower in alias.lower():
                        return {"field": field, "confidence": 0.85, "reason": f"表头模糊匹配 '{alias}'"}

        # 2) 数据值特征分析
        numeric_count = 0
        values = []
        for v in sample_values[:50]:
            v = v.strip()
            if not v:
                continue
            try:
                # 尝试去掉单位
                clean = re.sub(r"(cm|mm|m|kg|公斤|千克|g|台|件|个|箱|套|包)$", "", v).strip()
                num = float(clean)
                values.append(num)
                numeric_count += 1
            except ValueError:
                pass

        numeric_ratio = numeric_count / max(len(sample_values), 1)

        if numeric_ratio > 0.7 and values:
            avg_val = sum(values) / len(values)

            # 判断：序列/序号列 (1,2,3,... 递增) - 不应映射到 quantity
            if all(v == int(v) for v in values) and 1 <= avg_val <= 50:
                # 检测是否为序号类列：值分布在 1-max_val 之间，且几乎每个整数都出现
                if cls._looks_like_sequence(values, header_lower):
                    return {"field": None, "confidence": 0.0,
                            "reason": f"整数列 '{header}' 疑似序号/顺序列，不自动映射"}

            # 判断：数量 (小整数，1-30) - 优先判断，范围窄
            # 护栏：seq/sequence/顺序/次序/卸货 结尾的字段不是数量
            _seq_patterns = ["seq", "sequence", "顺序", "次序", "序号", "卸货"]
            _is_seq_header = any(p in header_lower for p in _seq_patterns)
            if not _is_seq_header and all(v == int(v) for v in values) and 1 <= avg_val <= 30:
                return {"field": "quantity", "confidence": 0.50, "reason": f"小整数均值 {avg_val:.0f}，疑似数量"}

            # 判断：尺寸范围 (10-500 cm)
            if 10 <= avg_val <= 500:
                return {"field": "length", "confidence": 0.55, "reason": f"数值均值 {avg_val:.0f}，疑似长度/宽度/高度"}

            # 判断：重量范围 (0.5-5000 kg) - 更大的范围
            if 0.5 <= avg_val <= 50000:
                return {"field": "weight", "confidence": 0.50, "reason": f"数值均值 {avg_val:.1f}，疑似重量"}

        # 3) 字符串内容分析
        text_values = [v for v in sample_values if v.strip() and not re.match(r"^\d+(\.\d+)?$", v.strip())]
        if text_values:
            # 检查是否包含城市名
            city_count = sum(1 for v in text_values if any(city in v for city in cls.CITY_KEYWORDS))
            if city_count > len(text_values) * 0.3:
                return {"field": "destination", "confidence": 0.75, "reason": f"含 {city_count}/{len(text_values)} 个城市名"}

            # 检查是否包含类别关键词
            cat_count = sum(1 for v in text_values
                           if any(kw in v for kws in cls.CATEGORY_KEYWORDS.values() for kw in kws))
            if cat_count > len(text_values) * 0.3:
                return {"field": "category", "confidence": 0.60, "reason": "含类别关键词"}

            # 默认 → 可能是名称
            if numeric_ratio < 0.3:
                return {"field": "name", "confidence": 0.40, "reason": "非数字列，疑似名称"}

        return {"field": None, "confidence": 0.0, "reason": "无法推断"}

    # ---- 序列/序号列关键词 ----
    SEQ_KEYWORDS = [
        "seq", "sequence", "序号", "顺序", "编号", "unload", "卸货", "排序",
        "index", "行号", "id", "no", "num", "number",
    ]

    @classmethod
    def _looks_like_sequence(cls, values: List[float], header_lower: str) -> bool:
        """判断整数列是否更像序号而不是数量。规则：
        1) 表头匹配序列关键词 → True
        2) 值呈现密集分布（从1开始的连续整数，去重后几乎覆盖全范围） → True
        3) 去重值个数接近原始值个数（>60%）且只有一个值的占比 <30% → True
        """
        # 规则1: 表头关键词
        for kw in cls.SEQ_KEYWORDS:
            if kw in header_lower:
                return True

        # 规则2: 密集连续分布 (如 1,2,3,4,5...)
        unique_vals = sorted(set(int(v) for v in values))
        if unique_vals and unique_vals[0] == 1:
            # 检查是否覆盖了大部分 [1, max] 范围
            span = unique_vals[-1] - unique_vals[0] + 1
            coverage = len(unique_vals) / span if span > 0 else 0
            if coverage > 0.6:
                return True

        # 规则3: 去重率高 (值差异大，不像数量)
        distinct_ratio = len(unique_vals) / len(values) if values else 0
        if distinct_ratio > 0.6:
            # 再确认不是"所有值都是同一个数"的情况
            most_common_ratio = max(values.count(v) for v in unique_vals) / len(values)
            if most_common_ratio < 0.3:
                return True

        return False

    @classmethod
    def _infer_and_parse_rows(cls, headers: List[str], rows: List[Dict]) -> List[Dict]:
        """对表头列表和数据行进行智能推断并解析"""
        # 收集每列的样本值
        column_samples = {h: [] for h in headers}
        for row in rows:
            for h in headers:
                val = row.get(h, "")
                if val:
                    column_samples[h].append(str(val))

        # 推断每列含义
        column_mapping = {}
        used_fields = set()

        # 第一轮：按表头名精确匹配
        for h in headers:
            result = cls._infer_column_meaning(h, column_samples.get(h, []))
            field = result["field"]
            if field and result["confidence"] >= 0.8:
                if field not in used_fields:
                    column_mapping[h] = field
                    used_fields.add(field)

        # 第二轮：按数据特征匹配（更宽松）
        dim_count = sum(1 for f in used_fields if f in ("length", "width", "height"))
        for h in headers:
            if h in column_mapping:
                continue
            result = cls._infer_column_meaning(h, column_samples.get(h, []))
            field = result["field"]
            if field and field not in used_fields and result["confidence"] >= 0.4:
                column_mapping[h] = field
                used_fields.add(field)

        # 第三轮：确保 name 字段
        if "name" not in used_fields:
            for h in headers:
                if h not in column_mapping:
                    vals = column_samples.get(h, [])
                    if vals and not any(re.match(r"^\d+(\.\d+)?$", str(v).strip()) for v in vals[:5]):
                        column_mapping[h] = "name"
                        used_fields.add("name")
                        break

        # 第四轮：补齐未映射的维度列（按顺序分配 length/width/height）
        dim_fields = ["length", "width", "height"]
        for h in headers:
            if h in column_mapping:
                continue
            vals = column_samples.get(h, [])
            if not vals:
                continue
            num_vals = []
            for v in vals:
                try:
                    num_vals.append(float(str(v).strip()))
                except:
                    break
            if len(num_vals) == len(vals) and num_vals:
                avg = sum(num_vals) / len(num_vals)
                if 1 <= avg <= 500:
                    for df in dim_fields:
                        if df not in used_fields:
                            column_mapping[h] = df
                            used_fields.add(df)
                            break

        # 第五轮：尝试将剩余数值列映射为 weight
        if "weight" not in used_fields:
            for h in headers:
                if h in column_mapping:
                    continue
                vals = column_samples.get(h, [])
                num_vals = []
                for v in vals:
                    try:
                        num_vals.append(float(str(v).strip()))
                    except:
                        break
                if len(num_vals) == len(vals) and num_vals:
                    avg = sum(num_vals) / len(num_vals)
                    if 0.1 <= avg <= 50000:
                        column_mapping[h] = "weight"
                        used_fields.add("weight")
                        break

        # 解析数据行
        items = []
        for row in rows:
            item = {
                "id": f"C_{uuid.uuid4().hex[:6]}",
                "name": "未命名",
                "length": 0.0,
                "width": 0.0,
                "height": 0.0,
                "weight": 0.0,
                "quantity": 1,
                "destination": "默认目的地",
                "destination_seq": 0,
                "category": "",
                "is_stackable": True,
                "max_stack_weight": 9999.0,
                "is_rotatable": True,
                "priority": 2,
                "shape": "标准长方体",
                "remark": "",
            }
            for h, field in column_mapping.items():
                val = str(row.get(h, "")).strip()
                if field in ("length", "width", "height", "weight"):
                    item[field] = cls._parse_number(val)
                elif field == "quantity":
                    item["quantity"] = int(cls._parse_number(val) or 1)
                elif field == "name":
                    item["name"] = val or "未命名"
                elif field == "destination":
                    item["destination"] = val or "默认目的地"
                elif field == "destination_seq":
                    item["destination_seq"] = int(cls._parse_number(val) or 0)
                elif field == "category":
                    item["category"] = val

            # 自动检测类别
            if not item.get("category"):
                item["category"] = cls._auto_detect_category(item["name"])

            items.append(item)

        return items

    # ================================================================
    # 自由文本解析
    # ================================================================

    @classmethod
    def _parse_free_text_line(cls, line: str) -> Optional[Dict]:
        """解析自由文本：名称 80x65x180cm 75kg 4台 到北京"""
        # 尺寸匹配: 数字x数字x数字
        size_pat = r"(\d+(?:\.\d+)?)\s*[xX×星]\s*(\d+(?:\.\d+)?)\s*[xX×星]\s*(\d+(?:\.\d+)?)"
        size_match = re.search(size_pat, line)
        if not size_match:
            return None

        l, w, h = map(float, size_match.groups())

        # 重量匹配
        weight_pat = r"(\d+(?:\.\d+)?)\s*(?:kg|公斤|千克|KG|Kg)"
        weight_match = re.search(weight_pat, line)
        weight = float(weight_match.group(1)) if weight_match else 0.0

        # 数量匹配
        qty_pat = r"(\d+)\s*(?:台|件|个|箱|套|包|只|袋|桶|卷|张|块|条|根)"
        qty_match = re.search(qty_pat, line)
        quantity = int(qty_match.group(1)) if qty_match else 1

        # 名称提取 (尺寸前面的部分)
        name = line[:size_match.start()].strip() if size_match.start() > 0 else ""
        # 清理名称中的数字和特殊字符
        name = re.sub(r"^\d+[\.\、\s]*", "", name).strip()
        name = re.split(r"[\d,，\s]{2,}", name)[0].strip()
        if not name or len(name) < 1:
            name_match = re.search(r"([\u4e00-\u9fff\w\-]+)", line[:size_match.start()])
            name = name_match.group(1) if name_match else "未知货物"

        # 目的地匹配
        dest_pat = r"(?:到|送往|发往|目的地|送达)[:：\s]*(\S+)"
        dest_match = re.search(dest_pat, line)
        if dest_match:
            destination = dest_match.group(1)
        else:
            # 尝试从城市关键词匹配
            destination = "默认目的地"
            for city in cls.CITY_KEYWORDS:
                if city in line:
                    destination = city
                    break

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
            "category": cls._auto_detect_category(name),
            "is_stackable": True,
            "max_stack_weight": 9999.0,
            "is_rotatable": True,
            "priority": 2,
            "shape": "标准长方体",
            "remark": f"从自由文本解析: {line[:80]}",
        }

    # ================================================================
    # 键值对映射
    # ================================================================

    @classmethod
    def _map_by_aliases(cls, raw: Dict) -> Optional[Dict]:
        """通过字段别名将原始键值对映射为标准格式"""
        item = {
            "id": f"C_{uuid.uuid4().hex[:6]}",
            "name": "未命名",
            "length": 0.0,
            "width": 0.0,
            "height": 0.0,
            "weight": 0.0,
            "quantity": 1,
            "destination": "默认目的地",
            "destination_seq": 0,
            "category": "",
            "is_stackable": True,
            "max_stack_weight": 9999.0,
            "is_rotatable": True,
            "priority": 2,
            "shape": "标准长方体",
            "remark": "",
        }
        found_any = False
        for raw_key, raw_val in raw.items():
            raw_key_lower = raw_key.strip().lower()
            for field, aliases in cls.FIELD_ALIASES.items():
                if raw_key_lower in [a.lower() for a in aliases]:
                    if field in ("length", "width", "height", "weight"):
                        item[field] = cls._parse_number(str(raw_val))
                    elif field == "quantity":
                        item["quantity"] = int(cls._parse_number(str(raw_val)) or 1)
                    else:
                        item[field] = str(raw_val).strip()
                    found_any = True
                    break
            else:
                # 未匹配的键，尝试作为名称或备注
                if not found_any:
                    item["name"] = str(raw_val).strip()
                    found_any = True

        if not found_any or (item["length"] <= 0 and item["weight"] <= 0):
            return None

        if not item.get("category"):
            item["category"] = cls._auto_detect_category(item["name"])

        return item

    # ================================================================
    # 工具方法
    # ================================================================

    @classmethod
    def _standardize_item(cls, item: Dict, warnings: List[str]) -> Optional[Dict]:
        """标准化单个货物条目"""
        # 确保必要字段存在
        name = str(item.get("name", "未命名")).strip()
        if not name or name == "未命名":
            name = f"未知货物_{uuid.uuid4().hex[:4]}"

        length = cls._parse_number(item.get("length", 0))
        width = cls._parse_number(item.get("width", 0))
        height = cls._parse_number(item.get("height", 0))
        weight = cls._parse_number(item.get("weight", 0))
        quantity = int(cls._parse_number(item.get("quantity", 1)) or 1)

        # 过滤无效数据
        if length <= 0 or width <= 0 or height <= 0 or weight <= 0:
            warnings.append(f"'{name}' 尺寸/重量数据无效，已跳过")
            return None

        if quantity <= 0:
            quantity = 1

        destination = str(item.get("destination", "默认目的地")).strip() or "默认目的地"
        category = str(item.get("category", "")).strip()
        if not category:
            category = cls._auto_detect_category(name)

        return {
            "id": item.get("id", f"C_{uuid.uuid4().hex[:6]}"),
            "name": name,
            "length": length,
            "width": width,
            "height": height,
            "weight": weight,
            "quantity": quantity,
            "destination": destination,
            "destination_seq": int(item.get("destination_seq", 0)),
            "category": category,
            "is_stackable": item.get("is_stackable", True),
            "max_stack_weight": item.get("max_stack_weight", 9999.0),
            "is_rotatable": item.get("is_rotatable", True),
            "priority": int(item.get("priority", 2)),
            "shape": str(item.get("shape", "标准长方体")),
            "remark": str(item.get("remark", "")),
        }

    @classmethod
    def _auto_detect_category(cls, name: str) -> str:
        """从名称自动检测货物类别"""
        for cat, keywords in cls.CATEGORY_KEYWORDS.items():
            for kw in keywords:
                if kw in name:
                    return cat
        return "普通货物"

    @classmethod
    def _parse_number(cls, val) -> float:
        """从任意格式字符串中提取数字"""
        if val is None:
            return 0.0
        if isinstance(val, (int, float)):
            return float(val)
        val = str(val).strip().replace(" ", "").replace(",", "")
        if val == "" or val == "-" or val.lower() == "null" or val.lower() == "none":
            return 0.0
        # 去掉常见单位
        for unit in ["cm", "mm", "m", "kg", "公斤", "千克", "克", "吨", "t", "g", "件", "台", "个", "箱"]:
            if val.lower().endswith(unit.lower()):
                val = val[:-len(unit)]
                break
        try:
            return float(val)
        except ValueError:
            return 0.0

    @classmethod
    def _describe_mapping(cls, item: Dict) -> Dict:
        """描述标准化后的字段映射"""
        return {k: type(v).__name__ for k, v in item.items() if k != "id" and k != "remark"}


def quick_import(data: Any) -> Dict:
    """快捷导入函数"""
    return UniversalImporter.import_any(data)
