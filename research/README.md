# LoadAgent 科研交接　R01–R33

建议先读[科研总报告 R01–R31](reports/LoadAgent科研总报告_R01-R31.md)，再跑下面的有限车源例子。**优先核实候选策略在独立货流里有多少次真正能改变决策。** R30 在一条已知合成货流里，将完整装载证书同时用于报价与开装，49 票离场秒数不变，模拟全程费用少 1,700 元。仅改报价则多付 5,700 元。R31 的四条新合成货流中干预均未触发，无法据此估计触发后的平均收益。R32、R33 转向企业数据质量，仍缺少验证现场收益的完整运输链。

## 从仓库根目录复算

以下命令在 Python 3.10 下验证。前四条仅用标准库。无需启动工作台、设置接口密钥或连接业务库。

```powershell
python -I -S -B research/benchmarks/finite-fleet-v1/recount.py
python -I -S -B research/benchmarks/finite-fleet-v1/probes.py
python -I -S -B research/audit_example.py
python -I -S -B research/check_delivery.py
```

- `TRACE_RECOUNT_PASS` 与 `PROBES_PASS` 核对 [R09 合成执行账](benchmarks/finite-fleet-v1/README.md)及其完整性和语义探针。四臂模拟中，同一未来换首车的现金差为零，却可能多一票超过 24 小时才离场。账本省略三维坐标，不能据此确认实体装载安全。
- `AUDIT_SYNTHETIC_PASS` 使用全新虚构数据检查关联键、货量容差、节点、登记时钟和费用。已有 pandas 时可另跑 `python -I -B research/audit_example.py --groups`，预期另见 `AUDIT_GROUPS_PASS`。
- `RESEARCH_DELIVERY_PASS` 核对 R09 分发清单与压缩包内容、R15 合成时间线、JSON 格式和各轮入口。历史验证 JSON 记载当时检查过的内容，不能作为本次全量重跑证明。

## 按问题找资料

| 轮次 | 研究问题与重点入口 |
| --- | --- |
| R01–R04 | [首轮立项](2026-12-01-first-round/Research_Overview.md)、[数据合同](round-02-serviceability/Data_Contract_Audit.md)、[承诺回放](round-03-commitments/Replay.md)、[报价参照](round-04-price-reference/Price_Reference.md) |
| R05–R08 | [事前对照](round-05-prospective/Comparison.md)、[助手回答与拒答](round-06-grounded-qa/Study.md)、[隐藏后续订单](round-07-hidden-suffix/Comparison.md)、[预约承诺](round-08-reservation/Decision.md) |
| R09–R13 | [有限车源](round-09-finite-fleet/Capacity_Proof.md)、[提前通知](round-10-advance-notice/Comparison.md)、[推迟承诺](round-11-defer-commitment/Comparison.md)、[几何与期限](round-12-geometry-deadline/Geometry_Proof.md)、[等底面积反例](round-13-equal-area/Geometry_Proof.md) |
| R14–R18 | [混合货重分配](round-14-mixed-reassignment/Cost_Bounds.md)、[返场时钟](round-15-return-clock/Thresholds.md)、[承托约束](round-16-support-competition/Geometry_Refinement.md)、[备用车](round-17-relief-truck/Restoration.md)、[最小车队](round-18-fleet-geometry/Minimum_Fleet.md) |
| R19–R22 | [混合货仿真](round-19-prospective-mixed/Simulation.md)、[首次叫车](round-20-first-call-choice/First_Call.md)、[报价车辆身份](round-21-quote-identity/Mechanism.md)、[高密度整组](round-22-dense-admission/Comparison.md) |
| R23–R27 | [部分报价](round-23-partial-quote/Method.md)、[动态对照](round-24-dynamic-partial/Study.md)、[同等履约成本界](round-25-equal-service-bounds/Bounds.md)、[固定预约](round-26-fixed-booking-witness/Method.md)、[多组匹配](round-27-portfolio-support/Proof_and_Value.md) |
| R28–R31 | [可执行报价](round-28-actionable-quote/Study.md)、[R29 未触发故停试](round-29-prospective-compact/Stop.md)、[贯穿报价与开装](round-30-continuous-certificate/Study.md)、[新货流留出](round-31-holdout-continuous/Study.md) |
| R32–R33 | [运单与批次覆盖](r32_real_data_audit/README.md)、[报表链与物理行程](r33_transport_chain/README.md)、[可移植方法](audit_methods.py)、[合成示例](audit_example.py) |

## 接手时的证据边界

- [试验登记](Experiment_Registry.md)、[决策记录](Decision_Log.md)、[阶段状态](CURRENT_STATUS.md)与各轮独立复核均为历史研究材料。接入产品前对照[工作台说明](../README.md)和当前源码，逐项确认策略、版本、运力、经营规则及计算预算。
- 归档、历史批次、历史引用、外部项目和原作者本机等标记保留引用背景。原实验目录、其他项目工作树、下载文献、附件和内部审计链留在各自保管范围。报告中与受控材料有关的路径做了删减，历史命令仅在对应旧环境及指定数据版本下适用。重跑应另建输出目录。
- R13 的 `existing-base/check_prefix.py` 依赖原三日合成批次、匹配的引擎与 openpyxl。R15 的 `figure/plot_occupancy.py` 还需返场核验批次、Matplotlib、原字体和外部排版工具。团队副本改用 `--audit-package` 显式传入排版工具目录，另用 `--out` 指向空目录。无需重绘即可查看[合成车队占用图](round-15-return-clock/figure/车次占用时间线.png)和[事件表](round-15-return-clock/figure/车次占用事件.csv)。
- R32、R33 仅交付重新整理的聚合结论、可独立使用的纯函数和合成复核示例。实际共享口径见[企业数据目录](../datasets/enterprise/)。企业原件、私有映射、逐行定位、个人信息和受控取证资料均不纳入本目录。
