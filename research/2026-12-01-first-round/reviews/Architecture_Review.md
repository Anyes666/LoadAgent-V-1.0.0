# LoadAgent 首轮架构审计

2026 年 12 月 1 日 · Agent 01 · 审查基线 `27514a7` 工作区源码与本地历史证据

## 结论

- **FACT** 日常新建任务运行 `S1_BATCH_V2`、`ECONOMIC_20H_V1` 和默认 `UNLIMITED_SOCIAL`。候选车型经过整票试装，仓储资源和整票经营条件共同决定开装。模拟器生成账本并通过复核后，用户才能保存回放。`src/CompetitionRun.tsx:12–43`，`workbench/competition/service.py:74–140,154–178`。
- **INFERENCE** 系统已有日内滚动的配载与调度耦合。几何可行性影响车型候选，补配可改变本车订单集合，装载耗时影响车辆和月台状态。外层依然按确定性的线路与车型优先级逐次处理，缺少装载失败诊断驱动的、有界的外层重新提案协议。用现行系统作基线，研究增量应落在可归因的诊断反馈和跨车次费用、时效结果上。`economic_20h/shared_sim.py:169–204,494–609,611–633`，`economic_20h/freight_selection.py:92–154`。
- **FACT** 主链的几何和账本证据范围是「可建模的货物、给定车型与场景参数、直接入库集货、装车、模拟离场」。货物到客户站点后的物理卸车、交付、实测车轴载重和紧固验收未进入日常计算闭环。`workbench/competition/input.py:18–20,59–92`，`economic_20h/shared_sim.py:400–455,645–661`，`economic_20h/batch_pack.py:323–340`。
- **INFERENCE** 首要架构风险是规则口径与证据接口分散。一个 `PASS` 可同时覆盖自写账本重算与调用同源几何判定，容易放大对“独立复核”的理解。性能方面需要逐段实测，才能从多次试装、规则复核、账本和索引中确定瓶颈。`warehouse_execution/competition_docks/independent_check.py:718–755`，`economic_20h/economic_check.py:51–73`。

下文简写 `economic_20h/` 为工作台的 `warehouse_execution/competition_docks/economic_20h/`。装载单元（handling unit，HU）指单张输入表一行对应的箱、带货托盘或其他明确申报的包装单元。

## 1. 日常调用链与存储

**FACT** `启动独立展示工作台.bat:2–5` 执行 `python -B launch.py`。启动器检查端口应用身份、工作区根和业务运行根，必要时启动 `backend.py` 8612 与本地 Vite 8611，前端请求通过 Vite 的 `/api` 代理发往后端。前端用 React、TypeScript 和 Three.js，后端用 Python `BaseHTTPRequestHandler`、SQLite，以及 `openpyxl`、NumPy、pandas 和 OR-Tools。日常默认数据库路径自动启用 `competition_only`，通用调度的创建草稿和启动写接口受限。`launch.py:77–96,116–138`，`vite.config.ts:12`，`package.json:1`，`requirements.txt:1–6`，`backend.py:289–317,345–352,400–421`。

```mermaid
flowchart TD
    A[批处理启动器] --> V[Vite 8611 与日常前端]
    A --> H[Python HTTP 8612]
    V --> UI[任务管理 → CompetitionRun]
    UI -->|导入、状态、开始、保存| H
    H -->|验证单表与原件| I[(showcase.sqlite3 数据集)]
    H -->|UUID、活动锁、预览| C[Competition.start / calculate]
    I --> C
    C -->|冻结源哈希及经济层覆盖| W[四线路离散事件仿真]
    W --> O[车型试装与经营初筛]
    O --> P[S1 选择首批整票]
    P --> T[补配并重算经营放行]
    T --> L[三维位置和装序复核]
    L -->|接受后占用资源| E[放置、释放、离场、计费事件]
    E --> R[仿真 JSONL 与 CSV]
    R --> K[独立进程复核与对账]
    K -->|PASS| M[project 投影、预览 ready]
    M -->|用户保存| S[(主库任务与输入快照 + warehouse.sqlite3 回放)]
    S --> X[(event_index.sqlite3 可重建索引)]
    S --> F[档案与仓储回放]
    X --> F
```

| 环节 | 本轮查到的实现 |
| --- | --- |
| Excel → 数据集 | **FACT** `competition-orders-v3` 表需 19 列。按票聚合，行保留唯一 HU、尺寸来源、毛重、承压、卸序。票内线路、时间和卸序一致，整票收入只记一份。开单及入库需落在前 21 天。日常 `calculate` 进一步要求每票运费存在且精确到分。原件、哈希、版本和规范结果由主库管理。`workbench/competition/input.py:15–22,51–125`，`backend.py:220–269,415–419`，`workbench/competition/service.py:110–119`。 |
| 开始 → 预览 | **FACT** UI 传 `dataset_id` 与请求 UUID，轮询状态，另行提交保存。后端派生 `RUN-EXP-…`，互斥锁和单槽预览限制并发，重试要与同一输入、策略、运力绑定。默认运行器从冻结引擎取材料，校对八个源脚本后复制本地桥接，再覆盖经济场景的八个模块。仿真与复核顺序各自最多等待 1,200 秒。运行中断、验证失败和通过有不同状态。`src/main.tsx:214–215,236–238`，`src/CompetitionRun.tsx:12–43`，`backend.py:409–414`，`workbench/competition/service.py:24–56,74–144`。 |
| 预览 → 日志与档案 | **FACT** 用户按保存后用 SQLite `ATTACH` 在事务内写任务、不可修改输入快照和仓储投影，随后刷新衍生事件索引。`event_index.py` 可按运行与模型哈希构建查询视图。独立进程的 JSONL、CSV 和 `check.json` 留在临时目录供本次检查和投影，退出临时目录后清除。保存模型含摘要、最终摆位、部分决策明细、输入及脚本指纹。完整候选、全量决策、计时和校验原报告另需研究运行账本。`backend.py:225–236,289–297,356–370`，`workbench/competition/service.py:110–140,154–178`，`warehouse.py:129–138`，`event_index.py:58–112`。 |
| 回放 → UI | **FACT** `project` 读取输入所记载的入库时刻，按模拟事件构造回放。最终三维摆位来自 `CARGO_PLACED`，交接、搬运轴线、集货区摆位是场景投影。决策只投影 `WAIT`／`START`，部分无关联车次的事件不进入界面。档案、分析和仓储消费保存结果，画面没有重新求解。`workbench/competition/replay.py:19–85,86–145`，`warehouse_api.py:9–43`，`archive_service.py:117–145`，`src/centre3d/replay.ts:101–166,268`。 |

**INFERENCE** `Competition` 用冻结实验材料快速建立可复核入口，适合保留作研究对照。业务镜像、资源和运行状态集中在 `World`，价格、选货、布局和执行确认仍牵涉多处读取。当前运行保存是面向回放的投影快照，形成科研可重放契约还需要保留当时的观察集、候选与执行账本。若事件索引刷新在提交后失败，调用可能报错而运行已保存，应把验证重点放在重试和按保存快照补建索引。`workbench/competition/service.py:154–178`，`event_index.py:94–112`。

## 2. 调度、配载和费用的实际顺序

1. **FACT** 事件时间用秒，优先队列按时刻、类型、插入号稳定排序。已开单未就绪货只暴露 `开单 + 120 秒` 代理预计时间，真实入库由自己的 `READY` 事件揭示。任务含 21 天数据与 48 小时收尾，公共终点按离场判定；48 小时入库到离场的票级统计另行计算。四个固定线路月台，各有供货与装车两台叉车，装车交接位可复用。`economic_20h/shared_sim.py:28–60,123–146,264–282,342–390,400–455,611–647`，`workbench/competition/replay.py:118–127`。
2. **FACT** 叫车前按可见就绪队列、候选车型、经营门槛和整票试装过滤，再比较优先票、能装整票数量、已经承诺的车源、报价和稳定顺序。`near_start` 还要求 30 票、46 个 HU、最老 10 小时或收尾不足 3 小时之一。默认场景每线路比较 6.8、9.6、13.75、17.5 米四档模型，预约后生成一辆单程车，响应 30 分钟。`BASE` 每方向四辆初始车源、48 小时周转。`economic_20h/shared_sim.py:28–53,95–102,169–259,441–455`，`economic_20h/fleet.py:4–9,25–33`。
3. **FACT** 车辆已入场且月台、人员和叉车可用时，日常策略从公开就绪集按入库顺序构造整票候选。票数 24、HU 数 36、重量或外廓容积达到对应容量的 80%、最老候选票等满 12 小时，任一条件可触发策略 `START` 请求。候选触发受开装前试装、资源和经营初筛约束。`economic_20h/shared_sim.py:494–548`，`economic_20h/s1_policy.py:11–59`。
4. **FACT** `START` 请求之后，试算法在保留基础票的前提下比较先进先出（FIFO）和约束规划布尔可满足性求解（CP-SAT）补配。它用当前已入库同线货，评估重量、体积、件数、时效、收入和尾货收入保留，再做三维试装、装序和完整规则复核。先行窗口最多 52 HU；补配上限受可离场时间及 80 HU 限制。`economic_20h/freight_selection.py:21–77,79–154`，`economic_20h/shared_sim.py:264–273,568–585`。
5. **FACT** 最终经营判断在补配后重算。最老票达到 20 小时可从时效分支放行；其余要求 `max(重量率,体积率) ≥ 50%` 且整票收入减车型报价、车辆已发等待费后至少 3,000 元。门槛失败可把策略 `START` 改为 `WAIT`。放行后才能接受通过装载复核的方案，锁资源、声明车次和安排事件。20 小时触发针对该批最老票和经营门槛，订单等待从实际入库计，司机等待从车辆到场计。`economic_20h/pricing_gate.py:5–24`，`economic_20h/shared_sim.py:342–391,568–608`。
6. **FACT** 单程仿真车费为线路公里数乘车型单价，四舍五入至最接近的 50 元倍数。价格版本由 `fleet.market_terms()` 提供。报价在选定车次开装时写入，到模拟离场时记为运输费。车辆到场后 30 分钟免费，之后按 120 元/小时计至开装或仿真截止，整数分计算。整票收入来自输入，投影的贡献为已发票收入减已记运输与等待费。`cost_social_fleet.py` 对独立接口提供多组件成本契约。`economic_20h/fleet.py:11–33`，`economic_20h/shared_sim.py:58–60,284–288,355–383,441–455,637–641`，`workbench/competition/replay.py:115–137`，`backend.py:422–429`，`cost_social_fleet.py:273–421`。

**INFERENCE** 当前单票 53–80 HU 即使存在满足车型与装载条件的摆位，孤立时也不能成为预约或开装首案，只有其他基础票先触发时才可能进入补配。源于 52 HU 的 `pack_orders` 预约边界与 `visible` 观察边界，兑现时允许 80 HU。超长测试已覆盖“体积合规但长度不合规”，两类失败需要单独区分。另一个可核对的边界是合规较晚卸序货经摆位调整方可装下时，预约阶段仍可能因保守单次布局而提前排除。二者需用规则已知可行的构造例验证在积压统计和解释中的表现。`economic_20h/batch_pack.py:86–178`，`economic_20h/shared_sim.py:169–204,264–273`，`economic_20h/freight_selection.py:92–150`，`tests/test_competition_run.py:142–170`。

## 3. 物理守卫和求解边界

| 约束 | 日常实际守卫与适用域 |
| --- | --- |
| 整票同车、容量、朝向与空间 | **FACT** `pack_orders` 整票选入，`certify_orders` 校对完整 HU ID 集、外廓和重量，`ordered_check` 校对最终顺序、朝向 0、有效容积、整车载重、边界、重叠及适用的前壁和预留区参数。日常输入仅接受普货长方体。类目未知、液体、危险品和非长方体会在导入拒绝。`workbench/competition/input.py:64–82`，`economic_20h/batch_pack.py:144–220`，`economic_20h/constraints.py:60–95`。 |
| 独立置顶字段 | **FACT** 日常 Excel 用「顶部可压」、顶部许用载荷及易碎表达承托时的接触禁压。字段表中没有独立的 `must_be_top`，也没有规定必须抬升至最高层或禁止正上方的任何投影重合。禁压货可以放在地板上并保持无上货。`workbench/competition/input.py:18–20,71–82`，`economic_20h/constraints.py:96–117`。 |
| 禁压、承托和叠层 | **FACT** 抬升货必须已装、单父、100% 平面包覆支撑，栈深最多三层，负重沿父链累加；任一下方单元易碎、禁压或超过 `min(自身毛重, 申报顶部许用载荷)` 则失败。构造布局阶段也维护层高、父尺寸与剩余承压。200 kg 阈值的原生重货规则报告存在被下方小重量／易碎货承托或悬空等条件，竞争证书把异常记录升级为阻断，此处不应解释为所有 ≥200 kg 货都必须落地。`economic_20h/constraints.py:96–117`，`economic_20h/batch_pack.py:86–105,201–234`，冻结 `S1_CROSS_DAY_V1/src/loadagent/domain/rules/rule_engine.py:723–828`。 |
| 重心、轴荷与加固 | **FACT** 最终规则计算静态货物水平重心，X 必须在车长 30%–70%，Y 必须在车宽 20%–80%。内部重心偏移有可选字段，当前上传契约无此列，按箱体中心；冻结 `R008` 本身也按几何中心计算，`warn` 会被竞赛认证阻断。`refine_front_layout` 可拦已有现场阻断证据，默认车型未填现场轴荷与紧固信息；竖向重心只进入布局指标，未设安全阈值。`economic_20h/constraints.py:37–58,80–85`，`economic_20h/batch_pack.py:229–234,323–340`，`economic_20h/fleet.py:4–9`，冻结规则引擎 `:835–878`。 |
| 装货与卸序 | **FACT** 车尾为 X=0。装载按连续 `load_seq` 回放，沿后门直线进入，检查已经就位货物是否阻挡。早卸货不能被更晚站货在门向、上方阻挡；同票卸站一致。可选 `load_after` 的内部先后字段没有通过日常表开放。模拟器到离场终止，卸序复核属于静态几何，叉车和托盘联合扫掠、移动运动包络、每个站点实物交接另需验证。`workbench/competition/input.py:75–92`，`economic_20h/constraints.py:60–125`，`economic_20h/loading_sequence.py:8–58`，`economic_20h/shared_sim.py:441–455`。 |

**FACT** `pack_orders` 先整体试装，失败后按优先级试着纳入各整票。空间构造用固定正立、叠柱和空闲最大矩形的短边适配，按卸站分带，并尝试整体平移来满足水平重心。`refine_front_layout` 在固定车辆和已选 HU 上比较原方案、平移和 12 个重构组合，按高度、车头空隙、内部间隙组成的元组排序，通过前序约束、支撑和原生规则后才可替换。`economic_20h/batch_pack.py:57–178,315–378`，`economic_20h/constraints.py:44–58`。

**FACT** 可复核术语有三层。`certify_orders`／独立检查器给指定坐标判定相对模型的可行性，无解搜索和最优性界。补配 `solve_mix` 使用单线程、种子 0、确定性时间预算 0.15，接受 `OPTIMAL` 或 `FEASIBLE`，模型仅覆盖离散选票的聚合容量和得分；三维、最终经营门槛和外层资源在其他阶段判定。实验中的 `exact` 也可能只指放松的整数车辆数问题，由 `experiments/cost_loading/policies.py:47–78` 自述。几何启发式找不到布局、聚合模型未找到方案、证明布局不可行、证明整个调度最优，是四个不同的证据等级。`economic_20h/batch_pack.py:181–234`，`economic_20h/freight_selection.py:35–77,121–150`。

**FACT** 第二进程按事件复算货票、车辆／月台、计费、时间和部分几何，逐车对照三维位置、容量、记录和终态。它自己的 `geometry` 与执行层有两套实现；经济检查里的 `verify_path` 直接调用执行层 `ordered_check`，验证车型优先次序也调用 `pack_orders` 和 `sequence`。因此 `PASS` 说明对应证据能对账且给定检查通过，未建立所有硬规则的差分独立性。`warehouse_execution/competition_docks/independent_check.py:141–181,350–432,615–755`，`economic_20h/economic_check.py:10–73`。

**FACT** 仿真 `COMPLETE` 表示时钟到达公共终点，检查器会返回 `pending`，并不要求其为零。只有 `DEPARTED` 进入当前完成统计。业务验收若要求全部发运，应在账本复核外独立检查积压、超期和尾货成本。`economic_20h/shared_sim.py:636–648`，`warehouse_execution/competition_docks/independent_check.py:741–755`，`workbench/competition/replay.py:119–129`。

## 4. 模块与历史实现的边界

| 模块或标签 | 当前可定位用途 |
| --- | --- |
| `src/`、根后端、`workbench/competition/` | **FACT** 前端与接口路由、数据和任务生命周期、日常仿真编排、结果投影分别有实际调用。工作台的分析答疑有独立接口，日常 `START` 链不调用模型。`backend.py:298–316,409–419`，`workbench/competition/service.py:106–140`。 |
| 通用 `S1`、`COST_NATIVE`、`COST_V2` | **FACT** 通用选择器为这三种策略按原生树、适配器文件及参数生成 `strategy_version`；通用 `S1` 经 `adapter.run` 进入原生运行，`COST_NATIVE` 用库存事件循环，`COST_V2` 用独立 `v2-native` 成本顾问、事件接收、滚动暂存和现场适配。共用的计划/结果契约不自动等同于相同的几何、承压、时间与价格。日常库限制这些策略的新建入口。`dispatch_config.py:14–67,129–179`，`adapter.py:97–124`，`cost_runner.py:13–23,76–99`，`workbench/cost_v2/adapter.py:14–49,107–131,287–334`，`backend.py:405–408`。 |
| `RUN-4L02-COST`、`COST_V2_REFERENCE_RESERVE_V1`、七月台 | **FACT** `RUN-4L02-COST` 出现在旧版历史作业讲解和冻结运行证据；`COST_V2_REFERENCE_RESERVE_V1` 由竞赛适配带有专用 `reserve_world.py` 与 `reserve_check.py`，日常 `start` 仍强制 `S1_BATCH_V2`。七月台有模拟实现和历史桥接，但当前 `/api/social-fleet/seven-run` 直接返回 HTTP 409，与根系统说明第 148 行的现行接入表述存在差异。`artifacts/competition-guide/RUN_20261119_123243_field_language/验收说明.md:20–23`，`workbench/competition/input.py:25–29`，`workbench/competition/service.py:74–83`，`backend.py:420–421`，`warehouse_execution/seven_workbench.py`。 |
| `G1`、`G2`、`G3`、`NOM`、`MPC` | **FACT** 工作台研究任务书的 G1–G3 是业务、全过程和联合优化交付目标，旧 G0 复核另有阶段命名。**UNKNOWN** 本轮三根目录实际日常入口未确认名为 NOM 或 MPC 的登记策略，也未建立它们与当前 G 阶段或默认策略的身份映射。策略研究及历史实验需独立核实证据根与运行配置。`docs/LoadAgent_Codex_科研与工程执行任务书_v1.2.md:17–26,741–747`，`artifacts/loadagent-g0/20261112-105511-708442/G0_ADMISSION_REVIEW.md:3–15`，`workbench/competition/input.py:23–29`，`dispatch_config.py:14–67`。 |

### 履约口径

**FACT** 日常合同以原票一车、同一卸站、整票可见入库为约束，`DEPARTED` 报作完成。v1.2 研究任务书要求以约定节点的实物卸货交接作为履约终点，并在拆分时核算原票守恒。两者的完单分母、时点和货物归属应显式区分。当前日常结果可作为离场基线，无法直接填补客户节点、签收、部分交付和拆子单字段。`workbench/competition/input.py:85–108`，`economic_20h/shared_sim.py:441–455,645–646`，`docs/LoadAgent_Codex_科研与工程执行任务书_v1.2.md:21–23,789–790`。

## 5. 两个独立项目的可复用边界

| 项目 | 实际联系和候选接口 |
| --- | --- |
| `外部课设` | **FACT** 独立课程项目有自己的启动器、8561 前端和课程数据。`backend/course_planner.py:8–9,18–42,44–62` 先对同目的地、统一托盘地板位做子集动态规划，按车辆趟数、并列时按总地板位排序，再调用本地复制的 LoadAgent `BlockSpaceSolver` 与装序函数。旧方案全落地、重量占位、原重量输出为空，保存 `must_be_top` 并检查上方投影。另有课程装车入口扫掠、交接互斥、经济指标和全天回放。可借用面向构造反例的装车审计和课程动作投影。合并前需适配毫米／米／厘米、车尾方向、结构字段、实测重量、课程资源及计费口径。课程数据不能用来校准企业票侧价格或证明通用三维最优。`外部课设\README.md:3–9,42–48,65–79`，`外部课设\backend\course_planner.py:64–108`，`外部课设\backend\course_loading_constraints.py:40–101`，`外部课设\backend\course_economics.py:20–45`。 |
| `外部教学项目` | **FACT** LogisticsLab `7b83ca2` 的 Web 与 Android 调用同一个 TypeScript 仿真包，有 `runExperiment`、`runWarehouse` 与 `runRackFlow` 三类教学运行。Web 走 IndexedDB，移动端走 Expo SQLite，保存本机记录与可重现输入/结果。仓储回放说明明确参考 LoadAgent 展示关系，实际引擎、货架与设备模型在项目内实现。基础配载检查长宽高、载重、重叠和支撑禁压，业务坐标从车厢前壁向车尾，和工作台约定相反，使用毫米、克。可借鉴版本化记录与事件投影。移植应走离线合成夹具或纯函数，禁止用教学结果替代企业条件下的几何规则或经营依据。`外部教学项目\docs\WAREHOUSE_REPLAY_0.2.md:3–5,18`，`外部教学项目\docs\DATA_CONTRACT.md:5–25`，`packages/simulation/src/{engine.ts:168–194,packing.ts:10–118,rackFlowRun.ts:87–205}`，`apps/web/src/{main.tsx:121–142,storage.ts:32–94}`，`apps/mobile/src/{RackApp.tsx:234–269,history.ts:56–118,217–267}`（后四组路径相对 LogisticsLab 根）。 |

**INFERENCE** 先跨项目交换受限数据契约和相同语义的合成夹具。单独编制坐标、单位、场景和版本转换，保留使用方自己的输入哈希与状态语义。课程托盘的置顶、LogisticsLab 的设备扫掠可用于提出反例，工作台应由自己的急件、票侧费用和运力规则给出决策。当前无跨项目共享数据库依赖的证据。

**FACT** 课程双层分支另把 `must_be_top` 托盘映射为 `can_stack=no`，并在承托关系检查中拒绝标记托盘作下层支撑。该例适合测试「禁止承托」与「绝对高度要求」是否被候选接口区分。`外部课设\backend\course_mixed.py:95–123`。

## 6. 验证记录、技术债务与推进顺序

### 现有证据

- **FACT** 本轮读取实际启动链、后端路由、主要决策点、测试断言与历史批次。用 `Get-FileHash` 对照 `engines/competition/RUN_20261118_21D_FLEET/实验条件.json`，八个冻结源脚本均匹配。另将历史 `ASSUMED-20261119-223422/config.json` 的 `engine_sha256`、`policy_sha256`、`batch_pack_sha256` 与当前经济层相应 `shared_sim.py`、`s1_policy.py`、`batch_pack.py` 对照，三个相同。启动器不会按同一过程对整棵原生规则树及所有本地覆盖脚本做 manifest 逐文件拒绝式验证。`workbench/competition/service.py:24–37,136–140` 与 `economic_20h/batch_pack.py:181–191`。
- **FACT** 历史 `artifacts/four-lane-billing/ASSUMED-20261119-223422/{config,check}.json` 记录 `S1_BATCH_V2`、`ECONOMIC_20H_V1`、`UNLIMITED_SOCIAL`、`near_start`，当时独立复核 PASS，模型接纳的 4,002 票全部离场。相关计费批次字段说明记录订单时点与部分货票属性来自企业数据，尺寸、承压、卸序和收入计价含构造或标定，另有缺原单体积的待补资料。聚合结果适用于该批输入及其生成规则。`artifacts/four-lane-billing/RUN_20261119_1795092952861/结算与字段说明.md:30–36`。
- **FACT** `tests/test_competition_geometry.py:26–102` 有缺字段、非法输入、异站阻挡、禁压和累积承压测试，`tests/test_competition_run.py:10–115,142–240` 有隔离 HTTP 生命周期、车辆几何及预约计价边界测试。通用调度和成本各有独立测试。`artifacts/cost-loading-experiment/RUN_20261121_001452_four-dock/report/EXPERIMENT_REPORT.md:55–68` 明示历史全因子结果来自同一轨迹，三次重复用于一致性与耗时。**UNKNOWN** 本轮未执行测试、重启服务、重跑仿真、打开业务数据库或连接实车，因此源码检查及历史记录无法给出当前端到端验收或现场作业结论。

### 优先基础设施

| 优先级 | 目标、依据与最小验收 |
| --- | --- |
| 1 | **INFERENCE** 冻结日常参考运行与可审计决策信封。记录输入／完整源树／配置指纹、虚拟时刻、观察、候选和淘汰理由、原选择、执行决定、原始事件和校验报告。保持薄适配，先做隔离哈希重放及归档后索引恢复，比较相同输入的事件、费用、摆位和来源语义。`workbench/competition/service.py:110–140,154–178`，`workbench/competition/replay.py:86–145`。 |
| 2 | **INFERENCE** 抽出明确版本的配载请求、可行解证据和失败原因接口。运行侧复用同源规则契约，验收侧保留不同实现和最小手算例。重点检查 52／53／80 HU、大小车型、跨卸站、人工缺字段、虚假几何可行及候选耗尽。避免将搜索失败写成物理不可装；同时分开 20 小时经营放行、按期离场与约定节点交付。`economic_20h/shared_sim.py:169–204,494–609`，`economic_20h/constraints.py:60–125`，`economic_20h/economic_check.py:51–73`。 |
| 3 | **HYPOTHESIS** 候选试装、补货回退与完整规则复核可能占长耗时任务的大部分计算时间。主链已有试装缓存和策略计时，最终布局、独立校验与投影调用缺少统一分段数据。先按缓存命中、调用数与耗时拆分预约试装、首案、CP-SAT、重排、原生规则、复核、保存与读取。在严格保持事件和账本一致的前提下再研究增量试装，以相同总预算比较单向组合与有限反馈。`economic_20h/shared_sim.py:169–195,485–492,570–590`，`economic_20h/batch_pack.py:336–378`，`warehouse_execution/competition_docks/independent_check.py:742–749`。 |

**INFERENCE** 研究后的实现顺序以契约、独立反例和计时基线为先。保留当前日常入口、冻结材料与实验原始记录，以独立数据库做候选验证；通过相同数据、资源、价格、时间、计算预算及几何守卫的对照，再决定是否接入新的策略。
