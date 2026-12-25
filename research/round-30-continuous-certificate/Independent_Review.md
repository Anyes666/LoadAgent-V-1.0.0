# R30 独立审稿：报价与实装连续证书

**裁决。集中带通过一个已知货流中的机制见证。** 连续报价与开装复核合用，实际由小车承运六张整票，结清账款由 45,200 元降至 43,500 元，49 票离场逐票同秒。连续报价单独做反增 5,700 元、晚一票，开装复核单独做与原生同账。均衡带四臂一致。正结果依赖真实开装和可溯源的整带派生证书，原始联合裁判在集中合用臂仍报连接失败。两条货流共用一个已知前缀，适用范围只到该复演工况。独立原账复算（归档 `RUN_20261202_035000_continuous-certificate/reviewer/recount.json`） · 独立派生证书（归档 `RUN_20261202_035000_continuous-certificate/reviewer/derived-manifest.json`）

## 对照与结清结果

A 指完整可见组的证书在每次合格原生报价中持续生效，沿用原排序。B 指车辆实际开装时，在原生装货补量后检验并构造当前全组。原生取 R24 归档，B 取 R28 归档，R30 按两项会签新执行 A 与 AB 各两条。独审匹配冻结中的 469 个源文件及会签版本，复算使用原始订单、车次、车籍、事件、费用和仓端资源，无新增仿真。PI 预登记（归档 `RUN_20261202_035000_continuous-certificate/inputs/pi-design.json`） · 模拟冻结（归档 `RUN_20261202_035000_continuous-certificate/simulation/freeze.json`） · 独审前置放行（归档 `RUN_20261202_035000_continuous-certificate/reviewer/pre-run-release.json`） · PI 会签（归档 `RUN_20261202_035000_continuous-certificate/pi/pre-run-release.json`）

| 已知货流 | 臂 | 结清应付（元） | 比原生（元） | 比原生离场（同秒／早／晚） |
| --- | --- | ---: | ---: | ---: |
| 均衡 | 原生、A、B、AB | 51,450 | 0 | 49／0／0 |
| 集中 | 原生 | 45,200 | 0 | 49／0／0 |
| 集中 | B | 45,200 | 0 | 49／0／0 |
| 集中 | A | 50,900 | +5,700 | 43／5／1 |
| 集中 | AB | 43,500 | −1,700 | 49／0／0 |

六日截点，八条对比账各有 49 票，24 小时和 48 小时均各 49/49，最大从就绪到离场 74,524 秒。全部具名车辆已回补，月台、装卸工、叉车、暂存位均无占用结尾，等待费均为 0。集中 A 的五票早 60 秒，一票晚 1,620 秒，绝对 24/48 小时统计掩盖了逐票退步。AB 比 A 少 7,400 元，同时五票比 A 晚 60 秒，一票早 1,620 秒。按逐票不晚义务，可主张 AB 相对原生及 B 的 1,700 元差额。逐票与分币（归档 `RUN_20261202_035000_continuous-certificate/reviewer/recount.json`）

## 真实报价与开装

集中带 149700 秒的原生菜单，9.6 米 `V3-02` 报 7,400 元、六票，6.8 米 `V3-01` 报 5,700 元、五票，两候选最早票相同。A 和 AB 每条货流在第一次开装前，14 次公开报价包及重算后的赢家逐项相同。集中带 14 次中，展示于当前完整已就绪组的小车候选均获证，首叫、同秒再次询价、后续询价和入场后询价的排序都重新计算。所有原生候选保留，扩大六票报价后仅替换原排序的票数项，价格、具名车、周期和公开最早票不变，原生试装缓存前后哈希相同。真 `CALLED` 于 149700 秒选 `V3-01`，同秒原生没有第二笔承诺。均衡带小车原生已报完整四票，两干预自然无作用。独立重算脚本（归档 `RUN_20261202_035000_continuous-certificate/reviewer/recount.py`） · 集中 A 原生报价与开装记录（归档 `RUN_20261202_035000_continuous-certificate/simulation/worlds-01/concentrated/A/stage.json`） · 集中 AB 原生报价与开装记录（归档 `RUN_20261202_035000_continuous-certificate/simulation/worlds-01/concentrated/AB/stage.json`）

151500 秒，两臂在同车和同一周期自然走到原生开装。A 原生补量仍只纳入五票六件，152310 秒离场，余下一票两件由大车另付 7,400 元于 153990 秒离场。AB 在原生挑定五票之后，使用当时已公开的六票重新构造，由小车装完八件，151770 秒装完、152370 秒离场、325170 秒回场。订单和装载单元的实际归属由原始 `START_LOADING`、逐件装入、`DISPATCH`、车次表、票表和原始资金账相合。对当前组重算原经营许可为 `AGED_SERVICE`，同线已就绪余票清零，原五票无新增 24/48 小时违约。R28 的一次低价预约、R30 A 持续报价、R30 AB 真开装三者产生不同结果，说明在本例中把报价清单延续到装货是独立门槛。集中 AB 原事件（归档 `RUN_20261202_035000_continuous-certificate/simulation/worlds-01/concentrated/AB/events.jsonl`） · 集中 AB 费用账（归档 `RUN_20261202_035000_continuous-certificate/simulation/worlds-01/concentrated/AB/costs.csv`） · [R28 独审](../round-28-actionable-quote/Independent_Review.md)

实际新计算共两次。集中 A 执行一次报价构造、约 2.97 ms 墙钟，集中 AB 复用同一完整公开组和车型规格的证书；其真开装另执行一次构造、约 3.47 ms，两个构造均记一次尝试，平台进程计时读数为 0 ms，受分辨率限制。AB 另有原生入口预检及构式以后验验收，进程计时约 31.25 和 78.13 ms，墙钟约 40.09 和 71.08 ms。原生没有这些额外计算。现有比较检验指定策略的机制与本例账目，无法估计无缓存成本、同算力收益或运营吞吐量。缓存与实际计时（归档 `RUN_20261202_035000_continuous-certificate/reviewer/recount.json`）

## 原连接失败与独立派生复核

集中 AB 原始整带证书返回 `SOURCE_OR_TERMINAL_UNBOUND / WORLD_EVENT_JOIN_MISMATCH:None`。原事件第 235–242 行的八个 `CARGO_PLACED` 各缺内层冗余 `placement.vehicle_id`，外层均有 `V3-01`。独审连接唯一的车次、原始叫车/到场/开装/发车/回场、车型资格、六张源票与八件装序，并与实际构式的坐标、尺寸、朝向和顺序逐字段比对。逐件前叉、后叉、暂存和接力时刻与仓端资源一致。临时投影只补这八个冗余车辆字段，记录逐行哈希；原档每个输入文件的 SHA-256 前后相同。父标签冲突、内标签冲突、重复件、坐标改动、接力时钟改动均被独立脚本拒绝。重绑及负控（归档 `RUN_20261202_035000_continuous-certificate/reviewer/derived_manifest.py`） · 原失败及派生结论（归档 `RUN_20261202_035000_continuous-certificate/reviewer/derived-manifest.json`）

目标车次保留原坐标与尺寸，原装序检查、独立精确和独立容差判定三方通过，改动量 0 cm。补冗余身份后的整带在原数值下仍有 `MEASUREMENT_INDETERMINATE`，集中 AB 共五份预约、五份实际装载：六份原数值通过，四份以源尺寸或限幅坐标建立独立见证。合取后的整带状态为 `WITNESS_MANIFEST_CERTIFIED`，资金及具名车闭环由另一条原账核验链验证。该层级只授权报告这一次回顾复演。新前缀能否触发、频率和经济效果仍需已登记的独立留出；任何一张票更晚、车辆或仓端未结清、缺物理证书，均不得晋级。原与派生逐组状态（归档 `RUN_20261202_035000_continuous-certificate/reviewer/derived-manifest.json`） · 四世界原摘要（归档 `RUN_20261202_035000_continuous-certificate/simulation/worlds-01/summary.json`）
