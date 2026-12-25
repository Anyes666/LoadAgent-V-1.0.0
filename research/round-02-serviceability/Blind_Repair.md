# 通用盲修复取回了双票反例的全部现金差额

2026-12-01 · 两张构造票 · `RUN_20261201_231000_serviceability/certificate/blind-repair-01`

**结论。** 同一双票工况中，正常构造的全时域模拟现金费用为 **18,850 元**，匿名、全落地的通用盲修复降至 **16,500 元**，达到固定报价和同线整票规则下的解析下界。两张票的开装、离场时刻均一致，两臂通过源订单绑定的全量始发证书。这个实例中，复杂联合机制相对通用盲修复的现金改进空间为 **0 元**。此前精确匹配后注入坐标得到的 2,350 元，可由简单通用机制全部取得。 配对原始结果（归档 `RUN_20261201_231000_serviceability/certificate/blind-repair-01/comparison.json`） · 原坐标注入对照（归档 `RUN_20261201_231000_serviceability/simulation/miss-economics-01/comparison.json`）

## 真实隔离仿真与触发规则

两臂分别在独立进程启动同一个现行四线路事件世界，使用相同的两票文件、S1 批次策略、20 小时经营放行、近开装叫车、无限社会运力、车型报价和 1,987,200 秒始发截止。两臂每次都先调用未改动的原构造器。通用修复只补原构造在当下完全返回空的候选，限制为 2–3 个装载单元，服从当次可用装载单位上限、货物声明以及实物载重体积、固定方向和全落地适用条件。执行点与原坐标试验一样，覆盖报价试装及开装初排。 实验脚本（历史引用 `experiments/serviceability/blind_repair.py`） · 冻结设计（归档 `RUN_20261201_231000_serviceability/certificate/blind-repair-01/design-freeze.json`） · 两臂共用票输入（归档 `RUN_20261201_231000_serviceability/certificate/blind-repair-01/orders.json`）

约束规划与可满足性求解器（CP-SAT）接收按当前输入顺序编号的匿名票与装载单元、固定占位线路名和车辆物理尺寸/容量。求解与触发均无目标票号、实际线路、预存坐标、票指纹或未来信息。求解结束后才把匿名装载单元恢复为实际标识，给出原始坐标，同时通过现行 `ordered_check` 和独立高精度几何裁判。仿真实际执行以后另用 `manifest-v2` 绑定源票、实际预约、货位、装车和离场。正常臂没有额外 CP-SAT 盲修复，故本比较衡量在相同原构造预算上增加少量搜索的结果。 通用全落地求解器（历史引用 `experiments/serviceability/booking_challenge.py`） · 正常调用记录（归档 `RUN_20261201_231000_serviceability/certificate/blind-repair-01/normal/pack_calls.json`） · 盲修复调用及原始摆位（归档 `RUN_20261201_231000_serviceability/certificate/blind-repair-01/blind/pack_calls.json`）

## 成本、服务与计算量

| 观察项 | 正常构造 | 通用盲修复 |
| --- | ---: | ---: |
| 全时域运输费 | 18,850 元 | 16,500 元 |
| 全时域车辆等待费 | 0 元 | 0 元 |
| 整票离场／装载单元／车次 | 2／4／2 | 2／4／2 |
| 哈尔滨对照车型 | 6.8 m | 6.8 m |
| 兰州三箱车型 | 9.6 m | 6.8 m |
| 原构造调用 | 10（报价 8、初排 2） | 10（报价 8、初排 2） |
| 原构造累计墙钟时间 | 1.10 ms | 1.07 ms |
| 额外求解调用 | 0 | 2（报价 1、初排 1） |
| 额外求解墙钟时间 | 0 | 合计 43.95 ms |
| 从调用额外求解到双验完毕 | 0 | 合计 70.64 ms |

相同的逐票时刻按仿真世界起点计秒。两张票均在 70,200 秒叫车，72,000 秒到场并开装。哈尔滨对照票 72,060 秒装毕、72,660 秒离场，兰州三箱票 72,120 秒装毕、72,720 秒离场。费用从实际收费事件和逐行账本两路核对。 正常费用（归档 `RUN_20261201_231000_serviceability/certificate/blind-repair-01/normal/costs.csv`） · 盲修复费用（归档 `RUN_20261201_231000_serviceability/certificate/blind-repair-01/blind/costs.csv`） · 两臂全量证书与车次时刻（归档 `RUN_20261201_231000_serviceability/certificate/blind-repair-01/comparison.json`）

同线路整票约束要求兰州和哈尔滨各至少一车。在两臂相同报价表中，两线路的最低独立运输价分别为 7,950 元和 8,550 元，车辆等待费非负，因而现金下界为 16,500 元。盲修复找到两辆最低价车型的可执行装载并保持同秒离场，达到了这个下界。以后在此机制上的复杂方法收益应相对通用盲修复检验，比较时同时控制额外求解预算和可见信息。 报价和共同条件（归档 `RUN_20261201_231000_serviceability/certificate/blind-repair-01/normal/config.json`） · 证据复算（归档 `RUN_20261201_231000_serviceability/certificate/blind-repair-01-validation.log`）

每次 CP-SAT 求解为 1 线程、种子 0，上限 2 秒墙钟和 0.2 确定性时间。动态两次都返回 `OPTIMAL` 并通过双验，分别耗时 21.34、22.61 ms，求解器报告的确定性时间均为 0.0007252，未逼近任一上限。`OPTIMAL` 是本次固定方向平面可行性模型的求解状态，完整运输现金最优性由上述下界完成证明。两臂世界各设 45 秒外层执行预算。 求解响应与预算（归档 `RUN_20261201_231000_serviceability/certificate/blind-repair-01/blind/pack_calls.json`） · 运行清单（归档 `RUN_20261201_231000_serviceability/certificate/blind-repair-01/manifest.json`）

## 九个冻结静态扰动

逐一读取此前已固定的长高扰动，只提交保存的订单与车型参数。九组原构造均为空，通用盲修复均找到两套裁判认可的摆位，全部保留。表中为求解器墙钟毫秒，九次均 `OPTIMAL`，未逼近时间上限。 静态订单（归档 `RUN_20261201_231000_serviceability/certificate/blind-repair-01/static-inputs.json`） · 静态逐例结果与坐标（归档 `RUN_20261201_231000_serviceability/certificate/blind-repair-01/static-results.json`）

| 三件货各自纵长改变量 | 高 40 cm | 高 50 cm | 高 60 cm |
| --- | ---: | ---: | ---: |
| −5 cm | 22.33 | 22.57 | 23.96 |
| 0 cm | 26.49 | 26.03 | 27.06 |
| +5 cm | 26.41 | 26.26 | 26.28 |

这是已知反例及其刻意构造邻域上的验证，静态 9/9 只提供局部机制证据。当前货物、报价、资源和服务时间均来自构造仿真，观测到的金额是仓端模拟运输与车等现金，覆盖始发离场。未估计现场收益、订单发生率、末端签收和大批量时延，也未对其余样本启动新求解。

复现时从工作台根目录运行，指定全新输出目录。已重新用原订单核验两臂、11 份恢复实际标识的原始摆位和完整收费账本，并校验 56 项封存文件摘要。 逐项复算日志（归档 `RUN_20261201_231000_serviceability/certificate/blind-repair-01-validation.log`） · 结论证据索引（归档 `RUN_20261201_231000_serviceability/certificate/blind-repair-01-claims.csv`）

```powershell
$batch = 'artifacts/research-initiative/RUN_20261201_231000_serviceability'
$env:PYTHONUTF8 = '1'
python -B -m experiments.serviceability.blind_repair --out "$batch/certificate/blind-repair-recheck"
```
