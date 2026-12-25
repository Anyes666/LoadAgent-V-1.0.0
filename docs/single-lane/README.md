# 单线发车、配载与有限运力研究

先打开[两票货该不该等](两票货该不该等.html)，对比公开算例在两种截止时刻下的装车选择。图内保留原作者与许可，导航已改为共享版路径。

历史实验的五份冻结协议通过源码摘要锁定。其中六处 `../../acceptance/` 引用指向受控机上的批次，克隆后请改查[证据摘要](../evidence/single-lane.md)和[批次目录](../evidence/batch-index.md)。

日常任务面向**多专线叫车**。日常新建任务的基准组合是 `S1_BATCH_V2`、`ECONOMIC_20H_V1`、`UNLIMITED_SOCIAL`。本页的单线算法在独立实验中运行，均未接入日常默认策略。

**九个名额只适用于特定货单的研究对照。** [468A/B 可见余货核查](../../experiments/linyi_visible_capacity/protocol.md)沿用 468 的 9 个固定名额，无回补。[单网点连续需求 SL1](../../experiments/linyi_single_lane/protocol.md)用两档车各两辆，考虑周转。下方人工例子则用 3 个名额。把任一车额写成统一业务上限，会改变研究问题。

## 先跑一组可手算的反例

从仓库根目录运行。交付核对环境为 Python 3.10.11、根目录 [requirements.txt](../../requirements.txt) 中的求解依赖与 pytest 9.1.1。示例无需服务、网络、订单档案或数据库。

```powershell
python -B -X utf8 -m pytest -p no:cacheprovider -q -s tests/test_linyi_transfer_synthetic.py
```

[示例代码](../../tests/test_linyi_transfer_synthetic.py)直接复用[人工货物与登记时刻](../../experiments/linyi_transfer/hands.py)、[五组决策](../../experiments/linyi_transfer/policy.py)和[轨迹复核](../../experiments/linyi_transfer/replay.py)。每 4 小时有一次发车机会，一班最多一车，登记 30 分钟后齐货，48 小时内离场。两组例子在第 1 班看到的 4 票完全相同。`pair_wave` 在首班后多登记 2 票。程序逐组打印班次、票号与未发列表，并从 pytest 临时目录重新读取压缩轨迹核对。

| 策略 | 第 1 班装哪几票 | 后续无新货 `pair_quiet` | 后续多两票 `pair_wave` |
| --- | --- | --- | --- |
| G1 等货、R 简单先发、E1 条件先发 | 1、2 | 3 车发完 | 3 车发完 |
| G2 等货加换票、E2 先发加换票 | 1、3 | 2 车发完 | 3 车用尽，第 6 票未发 |

第 3、4 票并排超宽，首班改装 1、3 可让第 2、4 票拼成下一车。若之后有重货登记，留住第 3、4 票反而能拆开配给重货。后一个情景中，漏发必须单列，不能计入节车收益。这个例子只验证决策机制，不估计实际发生率。

## 沿代码继续研究

| 要核对的问题 | 阅读入口 | 对照边界 |
| --- | --- | --- |
| 货物是否整票可装 | [传统先到先发](../../experiments/linyi_public_fifo/protocol.md)、[固定清单验装](../../experiments/linyi_loading_check/checker.py)、[疑难装法](../../experiments/linyi_tiling/protocol.md) | 先区分可验坐标、明确不可行和预算耗尽后的未定 |
| 何时发车、能否换票 | [滚动决策](../../experiments/linyi_rolling_v1/protocol.md)、[先发条件](../../experiments/linyi_early_dispatch/protocol.md)、[五组对照](../../experiments/linyi_transfer/protocol.md) | 保持相同可见信息、装载规则、车额及未发统计 |
| 已知未来能节省多少 | [全信息边界](../../experiments/linyi_frontier/protocol.md)、[构造反例](../../experiments/dispatch_information/protocol.md)、[预留货单](../../experiments/dispatch_holdcheck/protocol.md) | 离线参照、在线规则和预留验证要分别报告 |
| 预告不全时如何检查风险 | [可见队列下界](../../experiments/linyi_visible_capacity/minimum.py)、[独立复算](../../experiments/linyi_visible_capacity/independent.py)、[短期计划](../../experiments/linyi_window_plan/protocol.md) | 必要条件通过后仍要验装，不能把可见部分当全部需求 |
| 跨线用车和车辆返回 | [两线人工契约](../../tests/test_finite_fleet_certificate.py)、[车辆证据检查](../../experiments/serviceability/finite_fleet_certificate.py) | 核对车辆资格、叫车、到达、装车、发运与再次可用时间 |

## 可复验范围和输入追溯

- 历史协议、设计参数、源文件校验值和相对路径按原版保留。部分旧文档链接指向未随库分发的 `acceptance/`、`artifacts/` 和本地资料。开展新对照时保留原输入与协议校验，另建实验批次，遵循[实验记录规范](../../artifacts/README.md)。
- SL1、搬运单元和积压核查依赖受控台账及历史模型，见 [SL1 输入绑定](../../experiments/linyi_single_lane/source.py) 与 [校验值](../../experiments/linyi_single_lane/design.json)。数据源代号、匿名点位代号和汇总约束用于核对版本。企业原始记录、映射及逐票登记时刻不随本组代码分发。
- 公开货物来自 Krebs、Ehmke、Koch（2020）的[装载算例](https://open-science.ub.ovgu.de/items/227c71ae-9306-4e6d-adc3-ab7db75189a0)，按客户合票并移除原路网、客户时窗，改编货单及装法沿用 [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/)。[跨箱型设计](../../experiments/linyi_transfer/design.json)列出归档包、上游批次与验收记录的 SHA-256。[输入检查](../../experiments/linyi_transfer/inputs.py)还会核验协议原始字节及历史证据。仅有公开货物仍缺 A、B 受控时钟和上游批次，不能复原原始成绩。
- [装载成本分组实验](../../experiments/cost_loading/run.py)完整运行依赖两批隔离仿真库及引擎版本。其单元测试只用随库引擎和人工票。[可服务性证据](../../experiments/serviceability/certificate_run.py)与[双轨迹核查](../../experiments/serviceability/manifest_run.py)分别依赖 `BOUNDARY`、`PAIR` 和 `RED_TEAM` 指向的历史记录。缺档时原有 3 项回放测试显式跳过，其余人工测试仍应执行。
- [统计复算](../../experiments/research_initiative/recount.py)另用 SciPy。[自动化仿真制图](../../experiments/linyi_automation_paper/figures.py)依赖相应章节数据、Matplotlib、fontTools 及可变字体，可用 `--font` 指定字体。上述脚本不在小例命令中。

## 复跑本组测试

PowerShell 下按文件选择本组用例。角点搜索需要 `java` 和 `javac`，本次使用 JDK 17.0.19。缺少 Java 工具时其用例会另行跳过。用 `-rs` 查看原因。

```powershell
$groups = @(
  'cost_loading_factorial', 'dispatch_holdcheck_*', 'dispatch_information',
  'finite_fleet_certificate', 'serviceability_certificate', 'serviceability_manifest'
)
$groups += @(
  'backlog', 'buffer', 'certificate_*', 'early_dispatch_*', 'floor_check', 'frontier_*',
  'guarded_*', 'handling_units', 'joint_check', 'loading_check', 'notice', 'public_fifo',
  'queue_check', 'rejoin', 'rolling_v1_*', 'service_margin_*', 'shadow_fill_*', 'signal_*',
  'single_lane*', 'six_*', 'sparse_proofs', 'tiling_*', 'transfer_*', 'visible_capacity_*',
  'wait_*', 'window_plan'
) | ForEach-Object { "linyi_$_" }
$cases = $groups | ForEach-Object {
  Get-ChildItem -LiteralPath tests -Filter "test_$_.py" -File
} | Sort-Object Name -Unique | ForEach-Object { "tests/$($_.Name)" }
$cases.Count
python -B -X utf8 -m pytest -p no:cacheprovider -q -rs @cases
```

交付检查覆盖 76 个测试文件，1298 项通过、343 个子测试通过，3 项因缺上述历史档案跳过。这里没有运行企业数据回放、历史全量实验或大规模求解。
