# -*- coding: utf-8 -*-
"""
LoadAgent LLM 决策解释模块（原型系统）
========================================
调用 DeepSeek API（兼容 OpenAI SDK），把确定性算法输出的结构化配载结果
翻译为自然语言解释。

核心原则：算法做决策，LLM 做解释。
- 装箱坐标、规则校验、费用由确定性程序输出；
- 本模块仅生成自然语言解读，不参与任何计算决策。

设计参考：根目录 src/llm_polish.py 的 LlmPolisher。
适配数据结构：agent_system.models 的 LoadingPlan / RiskItem / Placement /
CargoItem 及 CostCalculator 的费用 dict。

无 API Key 时降级为固定中文模板文案，不抛异常、不阻断流程。
所有输出经安全后检：拦截"放心发车""无需调整"等禁用词。
"""

import os
import re
from pathlib import Path

try:
    from openai import OpenAI
except Exception:  # openai 未安装时也不阻断（走降级）
    OpenAI = None

from src.deepseek_answer_plan import (
    DEFAULT_MAX_RETRIES,
    DEFAULT_TIMEOUT_SECONDS,
    build_deepseek_client_options,
)

# ── DeepSeek API 配置 ──
DEEPSEEK_BASE_URL = "https://api.deepseek.com/v1"
DEEPSEEK_MODEL = "deepseek-v4-flash"

# ── 禁用词（LLM 输出中绝对不允许出现的短语，复用 src/llm_polish.py）──
BANNED_PHRASES = [
    "放心发车", "可以装车", "可以发车", "无需调整",
    "方案有效", "方案没问题", "一切正常", "没有问题",
]

# ── System prompt：安全底线 ──
_SYSTEM_PROMPT = (
    "你是物流安全助手。安全规则：如果方案存在超重、超尺寸等 hard 违规，"
    "或重量利用率超过 100%，你必须明确指出风险，绝对不能输出'放心发车'"
    "'方案有效''无需调整'等误导性表述。你的职责是保护装卸工人和驾驶员的安全。"
    "请用简体中文、通俗口语回答。"
)

# ═══════════════════════════════════════════════════════
# Prompt 模板（参考 src/llm_polish.py，适配原型数据结构）
# ═══════════════════════════════════════════════════════
PROMPT_SUMMARY = """你是一个物流安全助手。请根据以下数据写一段配载方案摘要（3-5句话）。
安全规则：如果重量利用率超过100%或存在危险级风险，必须明确指出"当前方案存在安全隐患，不能直接用于装车"。绝对不能说"放心发车""无需调整"。

车辆：{vehicle_type}（车牌{plate}），{inner_l}x{inner_w}x{inner_h}cm，限载{max_w}kg
已装：{placed}件，总重{total_w}kg，体积利用率{vol_pct}%，重量利用率{wt_pct}%
未装：{unplaced}件
风险：危险{danger}条 / 警告{warning}条"""

PROMPT_RISKS = """你是一个物流安全顾问。请按风险类型分组解读以下风险项（如"一、空间重叠""二、悬空支撑不足""三、超重"等）。

要求：
1. 同类风险合并说明共性后果，不必逐条展开——同一类型只需列关键货物ID、说明共同风险
2. 空间重叠（碰撞）：先说明"共 N 对重叠，集中在哪些区域"，再列举 3-5 个典型冲突对
3. 悬空/支撑不足：先说明"共 M 件货物底部支撑不足"，再列举典型，说明运输中可能倾斜或倒塌
4. 每条不超过 2 句话，禁止逐条展开成段落

风险列表：
{risks_text}"""

PROMPT_UNPLACED = """你是一个物流调度员。请为每件未装货物给出处理建议，每件 1-2 句话。
要求：具体、可操作，建议可以包括：换更大车型、拆分货物、调整路线、拒接该票等。

未装货物：
{unplaced_text}"""

PROMPT_REMINDER = """你是一个物流安全主管。请根据以下配载情况，写 3-4 条给现场调度员的操作提醒。
安全规则：如果重量利用率>100%或有危险级风险，第一条必须是"当前方案存在安全隐患，必须修正后再装车"。绝对不能说"可以发车"。

已装{placed}件，未装{unplaced}件，风险{risk_count}条（其中危险{danger}条），体积利用率{vol_pct}%，重量利用率{wt_pct}%。
车辆：{vehicle_type}，限载{max_w}kg，已装{total_w}kg。"""

PROMPT_COST = """你是一个物流费用顾问。请用通俗语言说明以下运输费用的构成是否合理，3-5 句话。
要求：点出主要费用大头，解释各项含义，并提醒这是平台估算参考价、实际以承运商报价为准。

运输距离：{distance}km（{trip}）
车辆数：{vehicle_count}
总费用：{total}元
费用构成：
{breakdown_text}"""


# ═══════════════════════════════════════════════════════
# 工具函数
# ═══════════════════════════════════════════════════════
def sanitize_ai_markdown(text: str) -> str:
    """清洗 LLM 输出中的波浪号，防止 Markdown 删除线误解析（复用 llm_polish 规则）。"""
    if not text:
        return ""
    return text.replace("~", "至")


def _apply_safety(text: str) -> str:
    """输出安全后检：清洗波浪号 + 拦截禁用词。"""
    text = sanitize_ai_markdown(text)
    for phrase in BANNED_PHRASES:
        if phrase in text:
            text = text.replace(phrase, "【需人工复核确认】")
    return text


def _resolve_api_key(api_key: str = None) -> str:
    """仅从显式参数或环境变量解析 API Key，不读取仓库内配置文件。"""
    return str(api_key or os.environ.get("DEEPSEEK_API_KEY", "")).strip()


# ═══════════════════════════════════════════════════════
# LLM 解释器
# ═══════════════════════════════════════════════════════
class LlmExplainer:
    """DeepSeek LLM 决策解释器。无 Key 时降级为模板文案。"""

    def __init__(
        self,
        api_key: str = None,
        *,
        timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
        max_retries: int = DEFAULT_MAX_RETRIES,
    ):
        self.api_key = _resolve_api_key(api_key)
        self.timeout_seconds = int(timeout_seconds)
        self.max_retries = int(max_retries)
        self.client = None
        self._no_key_reason = ""
        if not self.api_key or OpenAI is None:
            self._no_key_reason = (
                "DeepSeek API Key 未设置或 openai 未安装。"
                "设置方式：$env:DEEPSEEK_API_KEY='sk-xxx'（Windows）。"
            )
            return
        try:
            options = build_deepseek_client_options(
                self.api_key,
                timeout_seconds=self.timeout_seconds,
                max_retries=self.max_retries,
            )
            options["base_url"] = DEEPSEEK_BASE_URL
            self.client = OpenAI(**options)
        except Exception as e:
            self._no_key_reason = f"LLM 客户端初始化失败：{e}"
            self.client = None

    @property
    def enabled(self) -> bool:
        return self.client is not None

    def _call(self, prompt: str, max_tokens: int = 500, fallback: str = "") -> str:
        """调用 LLM，失败或无 Key 时返回降级文案。所有返回均过安全后检。"""
        if self.client is None:
            return _apply_safety(fallback) if fallback else f"[LLM 未启用] {self._no_key_reason}"
        try:
            resp = self.client.chat.completions.create(
                model=DEEPSEEK_MODEL,
                messages=[
                    {"role": "system", "content": _SYSTEM_PROMPT},
                    {"role": "user", "content": prompt},
                ],
                max_tokens=max_tokens,
                temperature=0.7,
                timeout=self.timeout_seconds,
            )
            text = resp.choices[0].message.content.strip()
            return _apply_safety(text)
        except Exception as e:
            note = _apply_safety(fallback) if fallback else ""
            return f"[LLM 调用失败: {e}] {note}".strip()

    # ── 维度 1：方案摘要 ──
    def explain_summary(self, summary: dict, vehicle=None) -> str:
        """
        输入：agent.get_plan_summary(plan) 的返回 dict（可选 vehicle 对象补充内尺寸）。
        输出：3-5 句方案摘要。
        """
        summary = summary or {}
        risk_count = summary.get("risk_count", {}) or {}
        vol_pct = _as_pct(summary.get("volume_utilization"))
        wt_pct = _as_pct(summary.get("weight_utilization"))
        inner_l = inner_w = inner_h = "?"
        if vehicle is not None:
            inner_l, inner_w, inner_h = vehicle.length, vehicle.width, vehicle.height

        prompt = PROMPT_SUMMARY.format(
            vehicle_type=summary.get("vehicle_type", "?"),
            plate=summary.get("vehicle_plate", "") or "无",
            inner_l=inner_l, inner_w=inner_w, inner_h=inner_h,
            max_w=summary.get("max_weight", "?"),
            placed=summary.get("total_items_placed", 0),
            total_w=summary.get("total_weight", 0),
            vol_pct=vol_pct, wt_pct=wt_pct,
            unplaced=summary.get("total_items_unplaced", 0),
            danger=risk_count.get("DANGER", 0),
            warning=risk_count.get("WARNING", 0),
        )
        fallback = (
            f"本车为 {summary.get('vehicle_type','车辆')}，共装载 "
            f"{summary.get('total_items_placed',0)} 件、总重 "
            f"{summary.get('total_weight',0)} kg，体积利用率 {vol_pct}%、"
            f"重量利用率 {wt_pct}%；未装 {summary.get('total_items_unplaced',0)} 件。"
            f"检出危险 {risk_count.get('DANGER',0)} 条、警告 {risk_count.get('WARNING',0)} 条，"
            "请结合风险清单人工复核后再装车。"
        )
        return self._call(prompt, max_tokens=600, fallback=fallback)

    # ── 维度 2：风险解读 ──
    def explain_risks(self, plan) -> str:
        """输入：LoadingPlan（读取 plan.risks，List[RiskItem]）。输出：逐条风险通俗解读。"""
        risks = getattr(plan, "risks", None) or []
        if not risks:
            return "本方案未检出风险项。仍建议装车前目视复核货物固定与重量分布。"
        lines = []
        for r in risks:
            level = getattr(r, "level", "")
            code = getattr(r, "code", "")
            msg = getattr(r, "message", "")
            sug = getattr(r, "suggestion", "")
            lines.append(f"- [{level}] {code} | {msg} | 建议：{sug}")
        prompt = PROMPT_RISKS.format(risks_text="\n".join(lines))
        fallback = "风险清单（原始）：\n" + "\n".join(lines)
        return self._call(prompt, max_tokens=8192, fallback=fallback)

    # ── 维度 3：未装货物建议 ──
    def explain_unplaced(self, plan) -> str:
        """输入：LoadingPlan（读取 plan.unplaced_items，List[CargoItem]）。输出：每件 1-2 句建议。"""
        unplaced = getattr(plan, "unplaced_items", None) or []
        if not unplaced:
            return "全部货物均已装入，无未装货物。"
        lines = []
        for u in unplaced:
            uid = getattr(u, "id", "?")
            name = getattr(u, "name", "")
            l, w, h = getattr(u, "length", 0), getattr(u, "width", 0), getattr(u, "height", 0)
            wt = getattr(u, "weight", 0)
            lines.append(f"- {uid} {name}（{l}x{w}x{h}cm，{wt}kg）：空间/规则限制未能装入")
        prompt = PROMPT_UNPLACED.format(unplaced_text="\n".join(lines))
        fallback = "未装货物（原始）：\n" + "\n".join(lines) + "\n建议：改用更大车型、拆分货物或另调一车。"
        return self._call(prompt, max_tokens=800, fallback=fallback)

    # ── 维度 4：调度提醒 ──
    def explain_dispatch(self, plan, risks=None) -> str:
        """输入：LoadingPlan + 可选 risks 列表。输出：3-4 条给现场调度员的操作提醒。"""
        risks = risks if risks is not None else (getattr(plan, "risks", None) or [])
        danger = sum(1 for r in risks if getattr(r, "level", "") == "DANGER")
        vehicle = getattr(plan, "vehicle", None)
        max_w = getattr(vehicle, "max_weight", "?") if vehicle else "?"
        vtype = getattr(vehicle, "vehicle_type", "?") if vehicle else "?"
        prompt = PROMPT_REMINDER.format(
            placed=len(getattr(plan, "placed_items", []) or []),
            unplaced=len(getattr(plan, "unplaced_items", []) or []),
            risk_count=len(risks),
            danger=danger,
            vol_pct=_as_pct(getattr(plan, "volume_utilization", 0)),
            wt_pct=_as_pct(getattr(plan, "weight_utilization", 0)),
            vehicle_type=vtype, max_w=max_w,
            total_w=round(getattr(plan, "total_weight", 0), 1),
        )
        fallback = (
            "1. 装车前核对装车顺序与目的地卸货顺序（后卸先装）。\n"
            "2. 重货在下、轻货与易碎品在上，避免压损。\n"
            f"3. 本方案检出危险 {danger} 条，务必先处理再发车。\n"
            "4. 装载完成后加固绑扎，确认重量分布均匀。"
        )
        return self._call(prompt, max_tokens=600, fallback=fallback)

    # ── 维度 5：费用解释 ──
    def explain_cost(self, cost_data: dict, distance_km: float = 0,
                     is_round_trip: bool = False) -> str:
        """
        输入：CostCalculator 结果 dict。
        兼容单车（含 breakdown/total）与多车（含 grand_breakdown/grand_total）两种结构。
        输出：费用构成自然语言说明。
        """
        cost_data = cost_data or {}
        # 兼容单车 / 多车
        breakdown = cost_data.get("grand_breakdown") or cost_data.get("breakdown") or {}
        total = cost_data.get("grand_total", cost_data.get("total", 0))
        vehicle_count = cost_data.get("vehicle_count", 1)
        dist = distance_km or cost_data.get("distance_km", 0)

        _label = {
            "base_fee": "基础出车费", "distance_fee": "里程费",
            "fuel_surcharge": "燃油附加费", "highway_toll": "高速费",
            "load_fee": "装货费", "unload_fee": "卸货费", "overtime_fee": "超时费",
        }
        lines = [f"- {_label.get(k, k)}：{v} 元" for k, v in breakdown.items()]
        breakdown_text = "\n".join(lines) if lines else "（无明细）"
        prompt = PROMPT_COST.format(
            distance=dist,
            trip="往返" if is_round_trip else "单程",
            vehicle_count=vehicle_count,
            total=total,
            breakdown_text=breakdown_text,
        )
        fallback = (
            f"本次运输共 {vehicle_count} 车、距离约 {dist}km，费用合计约 {total} 元。"
            f"主要构成：\n{breakdown_text}\n"
            "以上为平台估算参考价，实际费用以运输服务商报价为准。"
        )
        return self._call(prompt, max_tokens=600, fallback=fallback)


def _as_pct(v) -> str:
    """把 0~1 或 0~100 的利用率统一格式化为百分数字符串。"""
    try:
        v = float(v or 0)
    except (TypeError, ValueError):
        return "0.0"
    if v <= 1.0:
        v *= 100
    return f"{v:.1f}"


# ═══════════════════════════════════════════════════════
# 自测
# ═══════════════════════════════════════════════════════
if __name__ == "__main__":
    import sys
    _pkg_parent = str(Path(__file__).resolve().parents[3])
    if _pkg_parent not in sys.path:
        sys.path.insert(0, _pkg_parent)
    from src.agent import LoadingAgent

    print("=" * 60)
    print("LLM 解释模块自测")
    print("=" * 60)

    agent = LoadingAgent()
    items = agent.cargo_lists["CARGO_001"]
    vehicle_id = "VH_001"
    plan = agent.generate_plan(vehicle_id, items)
    summary = agent.get_plan_summary(plan)
    cost = agent.calculate_plan_cost(plan, distance_km=300)

    ex = LlmExplainer()
    print(f"\nLLM enabled: {ex.enabled}")

    outputs = {
        "方案摘要": ex.explain_summary(summary, plan.vehicle),
        "风险解读": ex.explain_risks(plan),
        "未装建议": ex.explain_unplaced(plan),
        "调度提醒": ex.explain_dispatch(plan),
        "费用解释": ex.explain_cost(cost, distance_km=300),
    }

    ok = True
    for name, text in outputs.items():
        print(f"\n【{name}】\n{text}")
        # 安全后检：禁用词不得出现
        for phrase in BANNED_PHRASES:
            if phrase in text:
                print(f"  [!] 检出禁用词: {phrase}")
                ok = False

    print("\n" + "=" * 60)
    print("自测结果：", "通过（无禁用词）" if ok else "失败（含禁用词）")
