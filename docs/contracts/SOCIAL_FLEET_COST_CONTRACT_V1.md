# 社会运力费用契约 V1

本契约服务于 COST_V2 的 SOCIAL_FLEET_V1 配置。首版交付 P0 契约和 P1 独立费用核算，P2 接入社会运力事件。参数标记 SIMULATED，货币为人民币，接口金额单位为整数分。

## 费用规则

| 项目 | 规则 |
|---|---|
| V1 / V2 / V3 / V4 | 每运输任务2000 / 2183 / 2396 / 2658元，读取 freight |
| xz_freight | 2041 / 2263 / 2471 / 2740，供独立敏感性实验读取 |
| 车辆等待 | 实际到场至第一单元开始装入车辆，每任务免费1800秒，之后120元/小时 |
| 叉车 | 80元/设备小时，按设备ID实际作业区间累计 |
| 人工 | 60元/人工小时，按人员ID实际作业区间累计 |
| 包装 | 载具、包材、前置包装人工分别核算 |
| 取消、救援 | 发生责任且费用缺失时为 UNKNOWN |

实际到场采用仓库签到完成、进入指定候车或作业区域的时刻。月台排队属于车辆等待。接单响应、车辆在途、装车至发车分别统计。货物等待、积压和暂存占用作为运营指标。

金额采用 Decimal 计算，每运输任务每费用项最终以 ROUND_HALF_UP 舍入到分，然后累计费用项。每次运输任务拥有独立ID，多订单共享一次报价和免费等待时长。

## 时间模型

每个订单以首单元实际到场起算48小时，与同单各行模板截止取最早值。运输任务截止再取所承运订单的最早截止，执行后检逐订单记录超期。

费用投影使用ETA中点，显示名称为“ETA中点情景下的预计车辆等待费用”。保守截止投影使用ETA最晚值。两条投影分别复制资源日历，预约工序并保留时间证据。

P1接收明确的顺序工序计划，每项工序指定资源ID、类别和持续秒数。开装下限综合车辆到达、整票就绪、月台和所需资源可用时间。工序逐项预约资源窗口并避开忙碌区间，最后一项完成视为预计发车。调用方在工序计划中提供搬运、装车、单元复核、整车固定和检查工时。P2将用实际仓库排程及事件驱动这些输入。

## 资源与费用类别

每个作业事件使用唯一ID、运输任务ID、资源ID和实际起止时间。相同ID重复上报须内容一致。同一资源、同一任务及类别的重叠区间合并，不同资源的工时分别累计。跨任务或类别重叠的归属冲突返回可定位错误。

人工字段 labor_cost_category 使用下列枚举。

| 类别 | 费用归属 |
|---|---|
| PRE_PACKING | packing_labor |
| WAREHOUSE_HANDLING | labor |
| LOADING | labor |
| SECURING | labor |
| INSPECTION | labor |

operation_coverage声明该任务已经完整采集的forklift、labor、packing_labor类别。已完整采集且没有工时记录的类别可确认0元。已有部分记录的类别显示暂估，尚缺依据的类别保留未知。该字段用于表达采集完整性。

## 账本与优化目标

Estimated保存候选报价、ETA中点情景费用和两条时间投影。Committed保存接单后的承诺报价和取消状态。Actual使用发车及实际作业事件确认费用。报表实际费用汇总读取Actual，三阶段明细分别保留。

候选目标只累计transport和vehicle_wait。人工、叉车和包装进入评价账本，资源日历参与可行性判断。缺少开装事件时，等待费截至observed_at显示暂估。发车后发生的实际超期仍保留已发生费用及失败订单。

汇总同时输出known_subtotal_cents、total_cents和incomplete_components。有未知或待反馈项时，total_cents为null。未接单、取消或拒单通过各自事件确定运输费用状态。

## 接口与复现

| 接口 | 用途 |
|---|---|
| GET /api/social-fleet/cost-contract | 读取契约、报价目录、哈希及三订单样例 |
| POST /api/social-fleet/cost-preview | 核算social-fleet-cost-input-v1，或校验并读取已冻结结果快照 |
| POST /api/social-fleet/cost-export | 使用input、format及result_hash导出JSON、CSV、XLSX或HTML |

输入包含observed_at、orders、resources、tasks及operations。完整字段见reference/social_fleet_cost_sample_v1.json。报告页进入“报告中心”，展开“社会运力费用核算”，可加载样例、读取JSON文件、核算及导出。

运行结果冻结输入、契约及报价目录，记录strategy_id、strategy_config_id、cost_contract_id、cost_contract_version、cost_contract_hash、vehicle_catalog_version、vehicle_catalog_hash、objective_config_hash、input_snapshot_hash和calculator_code_hash。参数哈希采用排序键、紧凑JSON、UTF-8的SHA256，文件字节哈希另存批次清单。

JSON结果快照可以重新读取及导出，校验内容、输入和契约哈希后展示其中的冻结金额。原有S1、COST_NATIVE和COST_V2运行继续通过各自原入口读取。当前报价目录提供四车型容量、载重及价格，P2补充几何和有限供给。

## 验收样例

三订单共用一次V2运输任务。实际等待60分钟，计费30分钟。叉车900设备秒、普通人工900人秒，前置包装人工完整采集为0秒。

| 费用 | 金额 |
|---|---|
| 运输 | 2183元 |
| 车辆等待 | 60元 |
| 叉车 | 20元 |
| 人工 | 15元 |
| 已知小计 | 2278元 |
| 完整总成本 | UNKNOWN，载具和包材待补 |

样例时间和作业节拍均为受控仿真数据。P1验证费用计算、候选目标、日历投影、页面导出和旧策略回归，P2验证动态叫车执行。
