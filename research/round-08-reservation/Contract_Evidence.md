# R08 取消与延期的合同取证

## 裁决

**在已查材料中未找到满足 R08 门槛的完整链。** 有独立于 R07 K1/K2 的已归档前缀和后来才开单的货票。也有程序支持预约前等待、到车后不开装，以及特定模拟状态下撤销车次。未找到一条可把当时允许的撤车或改约、承运方响应、有效报价和取消／等待清算，与相同义务下的末期清货和逐票结果连接起来的记录。现有证据可以解释机制，不能形成新的可执行动作菜单或可比较的终局费用界。[独审门槛](Independent_Review.md#L41) · [R02 数据合同审计](../round-02-serviceability/Data_Contract_Audit.md)

## 逐个动作核对

| 动作 | 已核实 | 关键缺口 |
| --- | --- | --- |
| **未下单，等下一次再叫车** | 四线 `near_start` 在门槛没到时暂不下单。R02 有一个独立的合成前缀，在较宽期限下明确执行了 `wait_until_reveal`，之后再选择车型，两种指定续流都完成了构造票。锁价、响应和零等候费用都是冻结假设。 | 未找到第二个已运行的四线窗口，能在同一可见前缀把立即叫车与有权限的暂不叫车同时列为可选动作，并冻结稍后仍有效的报价、车源响应与全量逐票结果。把门槛未到的被动等待当成主动可选会高估原动作集。 |
| **已叫车，到场后暂不开装** | 四线 `decide_route` 先要求到场车辆，再取得 `WAIT` 或 `START`。等待费按车辆到场至开装计，截点仍在场的另计至截点。`COST_V2` 也会为预测待就绪货返回 `WAIT_FOR_STAGING`。 | 这是开装时点决策。它不改承运预约时段，也未提供承运人同意改约、报价是否延续及新到场窗口的证据。截点等待计费无法代替剩余后续服务和承诺的结清。 |
| **已叫车，取消并释放货与车** | `BookingLedger.advance` 允许尚处于 `REQUESTED` 或 `ACCEPTED` 且没有实际占用提交的车次进入 `CANCELLED`，释放整票锁和计划资源。四月台归档规则 C 在开装时释放未确认的预约货；检查脚本还以 `finish` 原语覆盖取消／超时释放。费用模块能够读入 `CANCELLED` 事件。 | 模拟账本中的取消分支无独立承运响应、取消金额或取消自带等待结束事件。费用模块对有责任的取消返回 `UNKNOWN`，已到场但未开装的等候仍按 `observed_at` 暂估。释放预约货与撤回采购承诺均需独立事件。未找到同一已叫车辆的完整撤销、换车／重新分配、分项结算和全票交付链。 |
| **延后／改约一个既有承诺** | 四线记录原叫车、预计到车、到场、资源和离场。R03 做过在原车与原价继续有效假设下的长等候证书。 | 当前四线生命周期无改约事件；模拟取消账本也无 `RESCHEDULE` 凭据，重复同标识请求若改变内容会被拒绝。没有发现同一预约键的变更前后约期、权限与承运响应。R03 保留第三车属于外加约束，不能把这笔假设算进原合同的动作集合。 |

源码锚点：[日常叫车与到场假设](../../warehouse_execution/competition_docks/economic_20h/shared_sim.py#L206)（206–259 行）、[到场后复评](../../warehouse_execution/competition_docks/economic_20h/shared_sim.py#L494)（494–609 行）、[截点等候计费](../../warehouse_execution/competition_docks/economic_20h/shared_sim.py#L636)、通用成本顾问短等待（历史引用 `v2-native/src/loadagent/application/dispatch/cost_v2/optimizer.py`）（283–311 行）、[预约与取消状态机](../../dynamic_booking.py#L54)（54–83、85–116 行）、[费用责任与暂估](../../cost_social_fleet.py#L350)（350–384 行）、归档 C 预约释放（归档 `cost-loading-experiment/RUN_20261121_001452_four-dock/trial_engine/shared_sim.py`）、模拟释放测试（历史引用 `experiments/cost_loading/checks.py`） · [R02 预约前等待模型](../round-02-serviceability/Cost_and_Information.md#L60)

## 三个目录中最接近的证据

| 来源 | 正证和无法补齐的字段 |
| --- | --- |
| 工作台脱敏输入与公共合同 | R02 实际复算的票级 CSV 有 4,006 行、8 列。可读匿名票键、方向、开单、入库、总件、总重、总体积和历史票运费。9,223 条独立时间血缘只核对既有批次的入库时间。两个材料都缺同车预约、撤销、改约、承运回执和实际应付的联接字段，历史票运费属于票侧。总表明确保留真实取消权限、车源响应与末端交付未知，研究取消费和等候费是仿真假设。 字段计数（归档 `RUN_20261201_231000_serviceability/field/coverage.json`） · 规则总表（历史引用 `docs/contracts/LoadAgent_业务规则与计费规则总表.md`）（14–22、28–38、53–64 行） |
| 工作台四线历史归档 C 与 R03 | R02 已关联历史模拟里的 127 趟，34 趟含预约时仍未开单、最终实际随车的票。该批给出了第二类可重建的同场背景，不证明其中撤回或改约是合法动作。R03 同窗口换车型实际复演，59 票逐秒离场一致，但窗口末还有同样 4 票待发。其另一固定排程的第三次原预约失去资格，必须另外假设长等候时原车仍在、旧价继续有效。没有在该窗口执行撤销、改约或延期后重新叫车。 [预约与最终清单](../round-02-serviceability/Cost_and_Information.md#L52) · [共同前缀重演](../round-03-commitments/Replay.md#L25) · [第三车长等候的额外条件](../round-03-commitments/Fixed_Chain.md#L21) |
| 工作台 R05 冻结前瞻六窗 | 共 200 票、18 条完成的模拟轨迹，有完整预约、清算和逐票始发结果。每臂仍有未知票时作过 450 次报价评估，但实际车型对比和最低价臂 19 次换车均在当窗所有票就绪之后。保留为独立负证，未执行撤车、改约或预约前等待的同前缀对照。 实验报告（归档 `RUN_20261201_235600_prospective-booking/report/EXPERIMENT_REPORT.md`） · 范围核算（归档 `RUN_20261201_235600_prospective-booking/reviewer/scope-audit.json`） |
| 工作台社会运力费用样例 | 只读现存 `sample-input.json`，有 3 票、1 个任务。其 7 个事件分别是请求、接受、到场、开装、完装、加固完成、离场，没有取消与改约。测试里人为插入接单后 `CANCELLED`，断言取消责任费用 `UNKNOWN`。可复用事件映射和缺项语义，不能当作完整取消账。 样例（归档 `social-fleet-cost/RUN_20261113_180459_p0-p1/sample-input.json`） · 已验收范围（归档 `social-fleet-cost/RUN_20261113_180459_p0-p1/实施验收报告.md`） · 测试断言（历史引用 `tests/test_social_fleet_cost.py`） |
| `外部课设` 课设 | `docs/COURSE-ECONOMIC-DISPATCH.md:15,24–35,49–71` 固定 15 分钟响应用于提前通知或迟些通知的排程，包含车辆等候、货物滞留和离场。`backend/course_arrivals.py:19–48` 为尚未调用的车队生成通知，之后按固定提前期进站，进入月台时释放候车位。证明能够比较计划时机。该经济对照用已知到货和设计费用，未提供撤回／改约、承运接单反馈或实际付款与下游签收。R02 的 `data/course-source.json` 字段复核也显示两车型的实际可用数量与采购价均未填。 |
| `外部教学项目` 教学仿真 | `docs/DATA_CONTRACT.md:15–25` 和 `packages/simulation/src/types.ts:38–63` 有教学事件请求、离场、送达、返场和超期。`packages/simulation/src/engine.ts:239–341` 的 `deferred` 指暂未装入的货，随下一轮候车继续处理。教学固定输入及结果能检验资源、送达和待装投影，数据契约没有承运撤车、改约许可、报价版本或取消与等待结算。 |

## 搜索边界与可核验记录

只读核查工作台、`外部课设`、`外部教学项目` 的上述合同、源码、样本字段汇总和既有归档报告。首轮引用中的独立旧联合研究工作树与企业受控原件均在本次三根取证范围外。历史总结提到有模板误差导致的模拟纠正性撤销，只能定位线索，不能从摘要补齐同一可见前缀、费用和授权。没有扫描业务库与逐票私有内容，也没有运行调度、模型、测试、访问外部系统或新建场景。

本轮用 `rg -n -i 'CANCELLED|cancel|POSTPONE|RESCHEDULE|DEFER|WAIT'` 定位 `dynamic_booking.py`、`cost_social_fleet.py`、四线 `economic_20h` 和归档 `trial_engine`、有关测试、课程 `course_arrivals.py` 及教学 `engine.ts`，随后按行阅读状态转移和费用。对 R02 `field/coverage.json`、社会运力 `sample-input.json`、R03 `simulation/replay-04/comparison.json`、R05 `reviewer/scope-audit.json` 以 `python -B` 只读 JSON，输出固定字段计数或事件类型计数和 `sha256(read_bytes())`。另用 `Get-FileHash -Algorithm SHA256` 核验 R02 有限承诺模型结果。下列哈希用于固定来源证据，各条目均只满足部分门槛。

| 证据指纹 | SHA-256 |
| --- | --- |
| R02 有限承诺模型结果（归档 `RUN_20261201_231000_serviceability/raw/commitment/results.json`） | `189b2e28f25d2bcdab2cfebdde35bfe3551635e0176076c18b9ad8060e1a012c` |
| 社会运力样例输入（归档 `social-fleet-cost/RUN_20261113_180459_p0-p1/sample-input.json`） | `8fd9f1b840b393d7151f0a8844c35a84e555d0e28f482f2965757a650b1785c2` |
| R03 历史窗配对复演（归档 `RUN_20261201_234055_commitment-chain/simulation/replay-04/comparison.json`） | `ef7685315862e1f61118e491d28dfab2cf66ef4f6ff48a2e1a6cc53aa85d7d3d` |
| R05 范围核算（归档 `RUN_20261201_235600_prospective-booking/reviewer/scope-audit.json`） | `4cc80adefa4a30796ac813078b68448030045bd92e2559917310fd47a0e7150f` |

**取证终点。** 保留三种状态的已核实边界，即预约前等待、到车后待开装、变更既有承诺。R08 保留原先两动作和三个指定续流的结论。新增菜单需要一条不同前缀的同键证据，至少记 `known_at`、动作权限与有效期、受影响预约及承运确认／拒绝、新旧报价与车等终点、取消责任与费用、资源和货物释放及逐票结案。当前材料不足以把该分支推进为新的因果或费用评价。
