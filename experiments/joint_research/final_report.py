"""Publish the frozen report only with complete main, scale and independent evidence."""
import argparse
import csv
import math
import statistics as st
from pathlib import Path

from .design import METHODS,FAMILIES
from .main_analysis import table
from .runner import load


def read_csv(p):
    with p.open(encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f))


def yuan(cents):
    return f"{cents/100:,.2f}"


def percent(x):
    return f"{x*100:.2f}%"


def write_report(root):
    main=load(root/"tables/conclusion.json"); frozen=load(root/"freeze.json")
    audit=load(root/"review/final-audit.json")
    if audit["status"]!="PASS" or audit["totals"]["PASS"]!=len(frozen["cases"]):
        raise ValueError("仍有待处理的独立审查结果")
    primary=audit["primary_claim_recount"]
    ci=main["interval"]; ctrl=main["comparison"]; n=main["pairs"]; gates=main["gates"]
    for x,y in ((ci["point"],primary["mean_relative_saving"]),(ci["low"],primary["ci95"][0]),
                (ci["high"],primary["ci95"][1]),(main["module_mean_yuan"]["interaction_cents"],
                                                    primary["mean_four_cell_cash_interaction_cents"]/100)):
        if not math.isclose(x,y,abs_tol=1e-11):
            raise ValueError("主分析与独立重算发生差异")
    methods=read_csv(root/"tables/main-methods.csv")
    pairs=read_csv(root/"tables/paired-effects.csv")
    scale=read_csv(root/"tables/scale-frozen-runs.csv")
    field=read_csv(root/"tables/field-frozen-runs.csv")
    facts=load(root/"tables/extreme-cases.json")
    grid=main["module_mean_yuan"]
    full_assets=len(frozen["cases"])
    service_fail=len(primary["service_gate_failures"])
    adopted=(ci["low"]>=.02 and ci["half"]<=.01 and not service_fail and gates["response"]==n)
    if adopted:
        decision="该配置达到模拟场景内的采用门槛，可进入连续实单验证。"
    elif ci["high"]<.02:
        decision="置信区间上界低于预登记的 2% 商业研究门槛，保留较简单的单向方法。"
    else:
        decision="本次证据不足以按预登记条件采用反馈策略，保留单向方法作为比较基准。"
    lines=["# LoadAgent 四专线配积载与动态调度联合优化",
        "",f"**{decision}** {n} 条独立四线模拟轨迹上，J 相对开发选定的 {ctrl} 平均节省 {percent(ci['point'])}，"
        f"分层配对 95% 区间为 {percent(ci['low'])} 至 {percent(ci['high'])}。"
        f"两个方案均按时交接全部原单，另有 {service_fail} 条波峰轨迹的最长等待超过容许增量。", "",
        f"五方法主实验、24 月台结构/目标业务量/紧张资源及字段制度共 {full_assets:,} 次冻结运行，"
        f"独立程序从原始文件通过 {audit['totals']['PASS']:,} 次重算。正式源码摘要为 `{frozen['source']}`。"
        "所有金额均为模拟采购方在本运输段承担的应付成本。", "",
        "## 四线五方法", "",
        "每条轨迹包含 48 个原始订单，分别绑定兰州、哈尔滨、沈阳于洪和长春专线。"
        "履约看目标网点最后一件交接。不同方法在同一输入上配对，表内费用是每条完整轨迹的平均值。", "",
        "P0 按卸货站点分带装车，P1 允许跨站共享通道与有限转向。D0 按校准后的等待和载量阈值放行，"
        "D1 按整单时效、资源与报价预生成候选车次。P1D1 从这些候选中选车。J 还允许在装载检查发现问题后换货或换车型再试。","",
        "| 方法 | 常态平均应付（元） | 波峰平均应付（元） | 平均趟数 | 整单完成 | 整单准时 | 单轨迹求解中位（秒） |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    mtab={(r["family"],r["method"]):r for r in methods}
    for m in METHODS:
        norm,peak,allr=(mtab[k,m] for k in ("normal","peak","pooled"))
        lines.append(f"| {m} | {float(norm['mean_cost_yuan']):,.2f} | {float(peak['mean_cost_yuan']):,.2f} |"
                     f" {float(allr['mean_trips']):.2f} | {allr['completed']}/{allr['orders']} |"
                     f" {allr['timely']}/{allr['orders']} | {float(allr['median_run_seconds']):.3f} |")
    waits={(r["family"],r["seed"],r["method"]):int(r["max_wait_min"])
           for r in read_csv(root/"tables/main-trajectories.csv")}
    wait_fails=[r for r in pairs if r["wait"]=="False"]
    wait_examples="、".join(
        f"{r['seed']}（{waits[r['family'],r['seed'],ctrl]} → {waits[r['family'],r['seed'],'J']} 分钟）"
        for r in wait_fails)
    lines+=["","![四线两种到货节奏的配对节省率和平均费用](../figures/main-comparison.png)","",
        f"以同轨迹对照费用为分母，常态反馈费用改善均值 {percent(main['by_family']['normal'])}，波峰 {percent(main['by_family']['peak'])}。"
        f"两族各 {frozen['n_per_family']} 条，合并等权。半宽 {ci['half']*100:.2f} 个百分点，目标 1 个百分点。"
        f"完整订单门槛 {gates['complete']}/{n}，准时数非劣 {gates['punctual']}/{n}，"
        f"最长可用到开装等待不超过对照加 60 分钟 {gates['wait']}/{n}，计算响应与内存门槛 {gates['response']}/{n}。"
        "统计推断只针对这两类模拟轨迹。分线路、时效、超时与所有费用估值保留在原始表。"
        "[逐轨迹指标](../tables/main-trajectories.csv) · [全部配对差](../tables/paired-effects.csv)", "",
        f"J 在 {main['savings_signs']['cheaper']} 条轨迹费用较低，{main['savings_signs']['costlier']} 条较高，"
        f"{main['savings_signs']['equal']} 条持平。等待越界的种子及其对照与 J 的最长等待为 {wait_examples}。"
        "这一时长从 HU 物理可用计至实际成功开装，客户整单准时与场站久等分别考核。", "",
        "## 装载、调度和反馈各自起了什么作用", "",
        f"- 固定 D0 时，将分带构造 P0 换为允许共享通道的 P1，平均每条轨迹节省 {grid['P_saving_at_D0_cents']:,.2f} 元。"
        f"固定 D1 时，同一变化节省 {grid['P_saving_at_D1_cents']:,.2f} 元。", 
        f"- 固定 P0 时，D1 的时限、车型与拥堵择货相对 D0 平均节省 {grid['D_saving_at_P0_cents']:,.2f} 元。"
        f"固定 P1 时节省 {grid['D_saving_at_P1_cents']:,.2f} 元。四格交互 C11−C10−C01+C00 为 {grid['interaction_cents']:,.2f} 元/轨迹。",
        f"- 单向和反馈策略每线每次决定均最多检查 12 个提案，规划限时 0.4 秒。J 在该额度内最多尝试 2 次修复。全体轨迹共"
        f"尝试 {mtab['pooled','J']['repair_trials']} 次诊断触发的外层改变，其中 {mtab['pooled','J']['repair_commits']} 次成为实际预约。"
        f"与单向 C11 的平均增量为 {grid['feedback_saving_cents']:,.2f} 元/轨迹。"
        f"单向与反馈的总装箱调用分别为 {mtab['pooled','P1D1']['total_packing']}、{mtab['pooled','J']['total_packing']}。"
        "严格单向路径预先生成所有提案。关闭反馈对动作、分配及账本的一致性已用独立用例验证。",""]
    valuation=[r for r in read_csv(root/"tables/valuation-sensitivity.csv") if r["family"]=="pooled"]
    lines+=["每 HU 每小时的货物滞留估值按模拟轨迹离线计入。h=0 对应合同应付口径，另外两档取 1 和 5 元/HU·小时。","",
            "| 方法 | 平均可用等待（HU·小时） | h=0（元） | h=1（元） | h=5（元） |",
            "| --- | ---: | ---: | ---: | ---: |"]
    for v in valuation:
        if v["method"] in (ctrl,"J"):
            lines.append(f"| {v['method']} | {float(v['mean_hu_hours']):,.1f} | {float(v['mean_h0_yuan']):,.2f} |"
                         f" {float(v['mean_h1_yuan']):,.2f} | {float(v['mean_h5_yuan']):,.2f} |")
    lines+=["","[全部方法及场景估值](../tables/valuation-sensitivity.csv)",""]
    for label,case in zip(("最不利轨迹","最有利轨迹"),facts):
        diffs=sorted(case["fee_change_cents"].items(),key=lambda kv:-abs(kv[1]))
        changes="、".join(f"{k} {yuan(v)} 元" for k,v in diffs[:3] if v)
        lines.append(f"**{label}** `{case['joint_case']}` 的车次数由 {case['trips_control']} 到 {case['trips_J']}。"
                     f"对照减 J 的完整账单差为 {yuan(case['saving_cents'])} 元，主要分项为 {changes or '各项相等'}。")
        actual=case.get("sample_committed_feedback")
        if actual:
            applied=next((q for q in actual["diagnostics"].get("feedback",[]) if
                q["new_proposal"]["vehicle"]==actual["vehicle_id"] and q["new_proposal"]["hu_ids"]==actual["hu_ids"]),None)
            if applied:
                lines.append(f"例如第 {actual['at']} 分钟，{actual['line']} 的 `{actual['trip_id']}` 从"
                             f" `{applied['diagnosis']}` 诊断改变了外层提案，原提案 {len(applied['old_hus'])} HU，"
                             f"实际提交 {len(actual['hu_ids'])} HU，车型 {actual['vehicle_id']}。完整轨迹账单承担以上差额。")
        lines.append("")
    lines+=["[逐项费用与实际修复提案](../tables/extreme-cases.json) · [开发机制与淘汰记录](开发探索与候选决策.md)","",
        "## 目标规模与字段", "",
        "当前研究规模以每条专线 12 票、三票一波为基准。目标配置有 24 个月台与 24 条模拟专线，288 票/轨迹。"
        "结构对照在 24 条线间重分配同一批 48 票，因此专线分组、可合车机会和组织开销都会变化。"
        "目标波峰与紧张资源使用同一外部货流，后者固定较少叉车、暂存和车辆等待名额，另设班次与收货窗。","",
        "| J 的规模验证 | 轨迹 | 完整交接 | 准时 | 最差轨迹周期 p95（毫秒） | 最大单周期（毫秒） | 峰值进程内存（MiB） |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for f,sz,label in (("normal","four","四线常态"),("normal","structure","24 月台、固定总货量"),
                       ("normal","target","24 月台目标常态"),("peak","target","24 月台目标波峰"),("peak","stress","24 月台紧张资源")):
        g=[r for r in scale if r["method"]=="J" and r["family"]==f and r["scale"]==sz]
        assert len(g)==3
        orders=sum(int(r["orders"]) for r in g)
        lines.append(f"| {label} | {len(g)} | {sum(int(r['completed']) for r in g)}/{orders} | "
                     f"{sum(int(r['on_time']) for r in g)}/{orders} | {max(float(r['cycle_p95_ms']) for r in g):.2f} | "
                     f"{max(float(r['cycle_max_ms']) for r in g):.2f} | {max(float(r['peak_rss_mib']) for r in g):.1f} |")
    lines+=["","字段复验保持隐藏物理世界及订单义务相同，只改变规划时可见的外廓。"
        "即使各边都取保守上整，当实际底面小于模板时，原布局仍可能失去完整支撑。失败尝试占用设备和时间，取消、返工和重约费用按同一合同入账。"
        "采集应首先把原票与 HU 绑定，记录包装后实测长宽高和毛重、准运及堆码规程、原始拆分许可。"
        "下一步将发运、到站和末件交接、设备班次及真实采购附加价对应到同一车次，才能校准时间与费用。"
        "[字段、规模及逐线失败案例](字段与规模验证.md) · [场景策略知识库](../tables/knowledge.csv)","",
        "## 工程验收与后续研究","",
        f"工作台后端以只读研究回放展示原票余量、车次布局、逐站卸货、资源时段及已入账费用。"
        "原工作树的启动、业务库和默认策略保持原有状态。"
        "真实入口、模拟合同与原数据来源在各自版本中可追溯。"
        "[运行与恢复](../../../../docs/research/joint_v12/RUNBOOK.md) · [回放验收](../../../../docs/research/joint_v12/replay.md) · [可审阅差异](../delivery/joint-research.patch)","",
        "正式复核重建原订单与 HU、逐站阻挡、堆码与余载、资源区间、委托分摊及应付金额。"
        "真实客户签收、轴荷与地板/包装强度、承运价格和人员设备数据仍待现场核实。"
        "优先取得未用于开发的连续经营窗口，逐票对账和实测字段后，使用冻结的单向对照及反馈策略做影子运行，再决定是否申请策略接入。"
        "[独立终审](../review/独立终审.md) · [数据与规则合同](../../../../docs/research/joint_v12/data_contract.md) · [来源与方法](../../../../docs/research/joint_v12/method.md)","",
        "工程验收共通过 69 个测试及 5 个子测试。三日原入口的五份业务输出逐字节复现，单条冻结轨迹的事件、装载、分配、订单结果和现金账复跑一致。"
        "[测试输出](../logs/final-affected-tests.log) · [冻结复跑](../review/frozen-repeat/comparison.json) · [一次放行的提案与承诺](../review/proposal-trace-example.json)","",
        "包装模板、样例场景及算法可从源码包提取。复核和后续研究可沿执行计划及逐进程预算账恢复。"
        "[货物模板](../../../../reference/joint_research/packaging_templates.json) · [样例场景](../../../../reference/joint_research/example_world.json) · "
        "[源码包](../delivery/joint-research-source.zip) · [执行计划](../delivery/执行计划与检查点.md) · [实际计算用量](../tables/budget-summary.json)",""]
    (root/"report/EXPERIMENT_REPORT.md").write_text("\n".join(lines),encoding="utf-8")
    knowledge=read_csv(root/"tables/scenario-knowledge-frozen.csv")
    for f in FAMILIES:
        group=[r for r in pairs if r["family"]==f]
        for m,edge,amount in (("P1D0","在同一D0下改变物理构造","P_saving_at_D0_cents"),
                              ("P1D1","在同一P1下改变动态调度","D_saving_at_P1_cents"),
                              ("J","受限反馈增加的价值","feedback_saving_cents")):
            knowledge.append(dict(topic=edge,scenario=f+" 四线、准确声明",strategy=m,
                evidence=f"每完整轨迹平均节省 {st.mean(float(r[amount]) for r in group)/100:.2f} 元",
                required_fields="HU实测或可追溯模板、站序、原订单许可、可用时点、有效报价与资源容量",
                failure_or_limit="只覆盖固定参数族；比较以整单履约和应付为前提；见逐轨迹门槛",
                evidence_level="冻结合成轨迹；模块效应描述性，J的主要推断见分层配对区间",
                trajectory_count=len(group),run_ids="paired-effects.csv#"+f))
    table(root/"tables/knowledge.csv",knowledge)
    return {"adopted":adopted,"service_gate_failures":service_fail,"stats_matched":True}


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("batch",type=Path)
    print(write_report(p.parse_args().batch.resolve()))

