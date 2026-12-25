# 原始研究批次索引

路径相对原工作台根目录。它们是查证原报告与冻结清单的定位符。要复算历史实验，请先从归档持有人取得相应输入权限，核对清单的源代码、配置、工具、版本和输入来源，再使用隔离库与新输出目录。下列报告名和批次号可直接用于本机查找。

## 单专线、有限车额与装载

| 主题 | 原证据定位 | 结论状态 |
| --- | --- | --- |
| 单专线连续、逐日可行性 | `acceptance/临沂单专线研究可行性_20261216_203839/研究核查报告.md`；`artifacts/linyi_single_lane` 的 `RUN_20261216_203216_diagnostic` 和 `RUN_20261216_203609_review` | 662 票早期模型与登记节奏诊断，正式优化暂缓 |
| 装载单位与连续履约 | `acceptance/临沂装载单位与连续履约_20261216_205831/装载单位与连续履约核查.md` | 单件等效、面积与连续资源口径核查 |
| 积压与队首诊断 | `acceptance/临沂单专线积压诊断_20261216_220758/积压诊断报告.md`；`artifacts/linyi_backlog` 的 `RUN_20261216_215818_backlog`、`RUN_20261216_220628_queue`、`RUN_20261216_220649_queue` | 历史同批模型冲突，所见案例不估计频率 |
| 科研方案与模型推导 | `acceptance/临沂单专线科研方案核对_20261216_223014/证据与推导.md`；`acceptance/临沂数学模型与算法方案复核_20261217_032429/研究入口.md` | 方法设计、可改范围和手算，区别于试验成绩 |
| 传统调度 | `acceptance/临沂两组传统调度验收_20261216_230540/传统调度验证报告.md`；`artifacts/linyi_public_fifo/RUN_20261216_231120_fifo` | 主回归通过，366 有事后真假不可装复核 |
| 四组首次择时消融 | `acceptance/临沂配载与发车四组对照_20261216_233339/第二阶段四组对照报告.md` | 有恢复也有单票退化，472B 当时未证明整批无解 |
| 试摆、占地与末班 | `acceptance/临沂占地试摆与发车复核_20261217_001756/六组对照研究报告.md` 与 `472B整批可行性证明.md` | 旧规则探索和 472B 事后全批证书 |
| 验装漏判修复 | `acceptance/临沂验装漏判修复_20261217_013749/验收报告.md` | 30 正例、6 反例及 472B 回归 |
| 六组冻结验装复验 | `acceptance/临沂六组冻结验装复验_20261217_020154/六组对照研究报告.md` | 使用新验装对比，稳定联动未过 |
| 等货逐次反事实 | `acceptance/临沂逐次等货复核_20261217_024823/逐次等货研究报告.md` | 71 次单独取消，按完整批与全量履约分列 |
| LY-ROLL-1.0 | `acceptance/临沂首版联合决策验证_20261217_145109/首版联合决策研究报告.md`；`artifacts/linyi_rolling_v1/RUN_20261217_151457_main` | 技术通过，联动额外节车未过 |
| LY-EARLY-1.0 | `acceptance/临沂已齐货先发核验_20261217_164240/已齐货先发研究报告.md`；`artifacts/linyi_early_dispatch/RUN_20261217_165718_paired` | 开发回归通过，识别不出复杂推演独立贡献 |
| LY-TRANSFER-1.0 | `acceptance/临沂跨箱型配载与发车_20261217_180258/跨箱型调度研究报告.md`；`artifacts/linyi_transfer/RUN_20261217_183420_transfer` | 先发复杂度无增量，少数换票正例和延迟代价并存 |
| 开发集的全信息界 | `acceptance/临沂配载优化三小时研究_20261217_184725/研究结论与证据.md` 和 `模型与复验.md` | 车次、逐票离场、面积与三维筛选对照；下节分批定位 |
| LY-RESERVED-1.0 | `acceptance/临沂预留货单验证_20261217_215834/研究结论与下一步.md` 和 `复验与模型.md` | 预留主验收未过，按 A/B、箱型、可比货单和未定报告 |
| LY-VISIBLE-1.0 | `acceptance/临沂可见运力判断_20261217_223324/研究结论与下一步.md` 和 `复验说明.md` | A 当班可警告，B 关键班仍不可见，最少未发区间待闭合 |

### 12 月 17 日开发集分项批次

这些批次用 `artifacts/<目录>/<批次>/manifest.json` 找原清单。合并说明中的命令应与对应快照核对。试运行、失败和恢复的输出不同，不可混算。

| 目录 | 批次 | 内容 |
| --- | --- | --- |
| `linyi_frontier` | `RUN_20261217_190015_offline` | 原规则与全知界 |
| `linyi_signal` | `RUN_20261217_192030_pilot`、`RUN_20261217_192506_pilot`、`RUN_20261217_194321_pilot` | 信号三次试运行 |
| `linyi_signal` | `RUN_20261217_192114_online`、`RUN_20261217_192526_online`、`RUN_20261217_194352_online` | 前两批为旧轨迹空值表达和汇总顺序失败；后一批沿用第二批已有轨迹复算 |
| `linyi_tiling` | `RUN_20261217_193507_tiling` | 23 组缺证底面补证 |
| `linyi_service_margin` | `RUN_20261217_194930_margin` | 装载条件与省车时限边界 |
| `linyi_guarded` | `RUN_20261217_195919_pilot`、`RUN_20261217_195942_study` | 限制连续抢发 |
| `linyi_sparse_proofs` | `RUN_20261217_200742_sparse` | 逐车见证及等货的离线价值 |
| `linyi_shadow_fill` | `RUN_20261217_201810_pilot`、`RUN_20261217_201851_study` | 首车之后如何补货 |
| `linyi_rejoin` | `RUN_20261217_202844_rejoin` | 接回最短跨度 |
| `linyi_notice` | `RUN_20261217_203644_notice` | 逐班补货与有限预告 |
| `linyi_window_plan` | `RUN_20261217_204250_window` | 短窗口联合重排 |
| `linyi_buffer` | `RUN_20261217_205018_buffer` | 10 分钟压力的改配 |
| `dispatch_information` | `RUN_20261217_212137_information` | 相同可见过去的两种未来 |

### 预留、468 与可见车额分项批次

| 目录 | 批次 | 内容 |
| --- | --- | --- |
| `dispatch_holdcheck` | `RUN_20261217_220220_reference`、`RUN_20261217_220450_pilot`、`RUN_20261217_220847_study` | 冻结名单、试运、预留主检验 |
| `dispatch_holdcheck` | `RUN_20261217_220927_bounds`、`RUN_20261217_221148_cases`、`RUN_20261217_221208_cases`、`RUN_20261217_221440_cross` | 离线界、个案初始化失败、补证、独立交叉复核 |
| `dispatch_holdcheck` | `RUN_20261217_221743_recovery`、`RUN_20261217_221824_tight`、`RUN_20261217_222444_trade` | 续程界、时限下界、服务与补证 |
| `linyi_visible_capacity` | `RUN_20261217_224257_screen` | 初轮复验票序索引错位失败，保留六张已验车单 |
| `linyi_visible_capacity` | `RUN_20261217_224333_screen`、`RUN_20261217_224525_witness` | 修复后可见排除验证、离线续程补证 |
| `linyi_visible_capacity` | `RUN_20261217_224615_screen`、`RUN_20261217_224709_bounds` | 修复末班适配的主批次、未发上下界补证 |

## 四方向经营、仓储和阶段验收

| 主题 | 原证据定位 | 可用范围 |
| --- | --- | --- |
| 开发时间线与横向对照 | `docs/研究过程/LoadAgent_开发过程与结题证据审计.md` | 原型、S1/COST、四方向、课程、v1.2；报告内部对旧工作树的引用供归档持有人定位 |
| 三日计划导入与资源验收 | `artifacts/four-lane-task-plan/RUN_20261119_203104_6006/report/结论.md` | 556 票和 742 单元，19 趟，整票与资源点检 |
| 21 天计费与业务口径 | `artifacts/four-lane-billing/RUN_20261119_1795092952861/结算与字段说明.md` | 体积折算、分行记账、收尾，区分记录字段和构造值 |
| 三日调度根因 | `artifacts/four-lane-dispatch-diagnosis/RUN_20261119_204553_e89a/调度装载与等待诊断.md` | 重复预约、换车型与补票隔离验证 |
| 21 天因子主实验 | `artifacts/cost-loading-experiment/RUN_20261121_001452_four-dock/report/EXPERIMENT_REPORT.md`，同批 `experiment-plan.md` 与 `复跑与核查.md` | 三因素八组主结果、失败候选、二次与三次交互定义 |
| 早期合成留出 | `artifacts/competition-repair/RUN_20261117_candidate/update-package/files/native-source/data/research-fixtures/linyi_synthetic_v1/holdout_validation_report.md` | 静态搜索候选对照，MES v2.1 留出门禁 |
| 展示候选性能 | `artifacts/competition-repair/RUN_20261117_candidate/修复与验收说明.md` | 小样本端到端和 2,000 票前 128 点性能对照 |
| T0 迁移 | `artifacts/t0-digital-twin-audit-20261110/README.md` | 同一合成 Run 的身份、事件和坐标语义 |
| P0 储位 | `artifacts/warehouse-rack-p0/20261112-011041/P0-验收与冻结.md` | 仓储位置和虚拟包络 |
| P1 异常恢复 | `artifacts/warehouse-execution-p1/20261112-112449-732963-c-acceptance/P1-C-验收.md` | 隔离路径和故障注入回归 |
| G0 接入与补采 | `artifacts/loadagent-g0/20261112-105511-708442/G0_ADMISSION_REVIEW.md`；`artifacts/loadagent-g0-supplement/20261112-105854-161/G0_补采复核.md` | COST_V2 真实调用、未定证据、独立补采 |
| 既有候选范围诊断 | `artifacts/cost-v2-next-step/20261112-144351/方案与对照设计.md` | 旧 2,000 票冻结账本与短等对照设计 |
| P1-D2 短等 | `artifacts/warehouse-execution-d2/20261112-123119-419435/D2_EXECUTION_REPORT.md` 和 `D2_ACCEPTANCE_REPORT.md` | 隔离调度反事实、快照、逐次验收 |
| 48 小时跨日履约检查 | `artifacts/warehouse-48h-audit/20261112-133636-014/LoadAgent_48小时履约能力审计.md`；`artifacts/warehouse-48h-replay-prep/20261112-135123-409/48小时履约基线复验准备.md` | 合成压力批乐观界与跨日重放前置条件 |
| 地板补车设计与多列准入 | `artifacts/warehouse-48h-fleet-design/20261112-135526-908/七专线按货量补车设计.md`；`artifacts/warehouse-48h-fleet-check/20261112-140157-766/80趟方案执行准入校核.md`；`artifacts/warehouse-48h-multi-row-validation/20261112-140459-847/多列装车隔离试验报告.md` | 80 趟地板坐标与未通过的执行约束 |
| 社会运力合同 | `artifacts/social-fleet-cost/RUN_20261113_180459_p0-p1/实施验收报告.md` | 运输、等待、人工、设备账本，预计/承诺/实际区分 |
| 整仓研究 | `acceptance/临沂整仓仿真_20261215_080500/验收包/report/EXPERIMENT_REPORT.md` | 单日样本及整仓仿真、资源守恒、留置和运营条件 |
| 自动化仓教具 | `acceptance/临沂自动化仓_20261214_010500/交付/验收说明.md` | 教学设备接力。实机能力未测 |
