# 预约时的同整票条件预测

2026-12-02 · 冻结版本 `prospective-s1-same-loaded-tickets-v1`

该规则只在保留原最老票优先级、预计确认的整票有序清单完全相同、预计开装与离场均不晚、且预计运输加车等费用严格下降时，替换当前原报价。其余情况原排序继续生效。代码和预算已在前瞻封存窗口执行前锁定，开发验证只读取此前已公开的 R03 和 R04。 方法源码（历史引用 `experiments/serviceability/booking_forecast.py`） · 源码指纹与开发证据冻结（归档 `RUN_20261201_235600_prospective-booking/policy/design-freeze.json`）

## 决策合同

接口是 `choose_offer(world, route, offers, ready_rows, *, native_root=None)`，返回原格式的报价排名及单独证据。接入点在隔离 C 因子的 `World.vehicle_calls` 已生成原报价之后、正式预约之前。方案适用于近开装触发、无限社会车和现有 `S1_BATCH_V2` 整票规则。只从原 `offers` 挑选处于市场状态、与原第一名的最老整票优先键 `(ready, id)` 相同、报价严格更低的报价。保留旧价、原版触发规则和正式整票复核。 [现行报价排名](../../warehouse_execution/competition_docks/economic_20h/shared_sim.py#L169) · 归档 C 的承诺排他规则（历史引用 `experiments/cost_loading/prepare.py`）

每个车型只前推到同一固定到车秒。条件是该秒没有新增入库或竞争开装，已承诺作业按已发布的装毕、离场时刻释放原资源。只使用实时已就绪队列、当前预约占有、进行中的作业及其承诺释放、当前车型报价和共同截止。释放时刻按班组／叉车在装毕、月台／暂存格在离场区分。同一线路的已开单未入库仅作存在信号，有此信号便弃权。该入口比标准策略的预告列表更保守，因为过了显示预计时刻仍待入库的已开单也会阻断替换。遇到尚未开装的在途或已到场承诺、计划释放后仍无足够资源、原叫车触发不成立或原截止不足，均保留原报价。读取实际未来到货、未发布订单、历史终案、实际后验离场或未来事件队列不属于这个条件快照。 [现行显示窗口](../../warehouse_execution/competition_docks/economic_20h/shared_sim.py#L264) · [现行资源释放](../../warehouse_execution/competition_docks/economic_20h/shared_sim.py#L435)

每个报价构造一个独立的预测分支。使用运行中的有效引擎重新检查到场车型和可见整票窗口，创建独立的 S1 实例，把候选预约清单锁在它自己的分支内，按原 C 规则排除他车预留。调用原生开装、整票补配、经营放行、最终布局改良和正式安全复核。预计确认清单采用补配后的有序整票，不要求预约清单一致。任一分支无法预测同秒开装时，不向后搜索其他开装窗口。两边均有正证后比较完整有序票清单、预计开装、预计离场和费用，在合格项中选预计费用最低者。原业务仍在真实到车后重做决策。 [现行 S1 开装](../../warehouse_execution/competition_docks/economic_20h/s1_policy.py#L21) · [现行补票](../../warehouse_execution/competition_docks/economic_20h/freight_selection.py#L92) · [现行最终开装](../../warehouse_execution/competition_docks/economic_20h/shared_sim.py#L494)

每次比较最多检查原车及三个更便宜的原车型。1 秒墙钟守护在每个同步预测调用前后检查，超限时整次退回原报价。原生函数无法在调用中被该守护抢占。分支的 S1 计数、报价试装缓存、预约占有和输出均隔离，不写真实决策流水。开发探针逐项核对原队列、资源、车态、缓存、顺序号和写入位置。运行器可同时测量各臂的影子调用，额外算力按实际耗时报告。 开发探针（归档 `RUN_20261201_235600_prospective-booking/policy/development.py`） · 冻结预算（归档 `RUN_20261201_235600_prospective-booking/policy/design-freeze.json`）

## 排名为何需要比较预计确认单

在无限市场车报价中，现行排序先比较最老票的就绪时间和身份，再比较负的预约整票数、供给状态及报价。所有待比较车均为市场车，供给状态的键相同。若最老票及预约票数都相同，较低报价已经排在前面。严格比较预约有序清单会自动固定最老票和票数，因而在该同状态竞争中无法从后排找到更低价。可产生不同选择的情形是更便宜的报价在原预约清单上票数较少，却在同一条件快照经过 S1 开装、补票和复核后，得到与原报价相同的实际确认清单。原价最低并不保留更大的待发货组，R04 已经给出反例。 [原排序键](../../warehouse_execution/competition_docks/economic_20h/shared_sim.py#L196) · [R04 低价先行反例](../round-04-price-reference/Price_Reference.md)

## 冻结前的开发复核

R03 恢复原兰州首个预约前缀，原报价 17.5 米对应 39 票，13.75 米对应 36 票。快照另有一个 `CALLED` 承诺车，故新规则保留原排序。此前 R03 的强制单次替换收益仍属于归档窗口的条件性机制证据。R04 四个原叫车快照均保留原排序。其最危险的两张并发票在原首个叫车快照上，9.6 米基线到车秒仍返回 `WAIT`，因此保留原车。 五个开发快照与重复状态核对（归档 `RUN_20261201_235600_prospective-booking/policy/development-run.json`） · [R03 有界回放](../round-03-commitments/Replay.md)

为核对完整正证路径，复用 R04 已公开的两张并发票，读取原首次开装秒，专门构造“到车秒恰为该开装秒、资源空闲”的影子快照。9.6 米与 6.8 米均经 S1、补票和最终复核返回可开装；前者确认两票，后者只确认一票，因而保留原报价。六个开发快照均重复两次，真实 World 状态和日志位置未变。这是执行路径与信息边界的核验。前瞻连续窗口的实际替换、完整费用和尾部服务由封存评测报告。 到车秒双分支原证据（归档 `RUN_20261201_235600_prospective-booking/policy/arrival-check.json`） · 执行路径探针（归档 `RUN_20261201_235600_prospective-booking/policy/arrival-check.py`）
