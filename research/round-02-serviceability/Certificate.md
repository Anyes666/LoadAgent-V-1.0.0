# 整票可服务性的独立几何与资源裁判

2026-12-01 · Phase 1 · `RUN_20261201_231000_serviceability/certificate`

**结果。** 新增源订单绑定的全量始发离场证书。三箱配对实验的两组各包含两张必发票、两趟车、四个装载单元，均通过完整始发核验。严格证书共 16 项冻结案例符合预期，其中四组红队反例的旧局部资源检查均通过，严格入口分别因未就绪、漏发、伪报最大单票数或空车次票表拒绝。原 31 项几何与局部资源核验继续作为专项证据。

## 签认依赖及状态

53 箱构造排程在 4 个循环中继货位的假设下能通过资源证书。若要求该单票的 53 个装载单元同时占位，52 个货位上限无法满足。现有代码执行时使用有限货位循环装车，预约和开装候选仍按整票和可见货位过滤。**整票全量同时暂存是否是现场业务硬约束，当前没有签认。** 当前正例支持两种假设产生不同服务结果。原 53 箱整票的合法可调度性、拆票权限、影响发生率与真实成本仍待取证。 [预约、候选、装卸占用代码](../../warehouse_execution/competition_docks/economic_20h/shared_sim.py)

本批为 `TESTED`。首轮比赛应用程序接口的三个冻结回放中，实际载入的 5 车布局均通过独立几何复核。53 箱原单票所在回放只有哈尔滨对照车通过检验，兰州试验票未发。另有首轮 52/53/80/81 箱单车独立摆位，按冻结夹具说明从票号、箱尺寸与质量重建完整票集合。所有输入来自构造示例与隔离仿真。 首轮回放汇总（归档 `RUN_20261201_224127_first-round-audit/raw/boundary/outcomes.json`） · 四个冻结摆位（归档 `RUN_20261201_224127_first-round-audit/raw/boundary/witnesses.json`） · 造数脚本（历史引用 `experiments/research_initiative/boundary_probe.py`）

## 可复核边界

| 证据 | 裁判结果与范围 |
| --- | --- |
| 52、53、80 箱冻结摆位 | `GEOMETRY_CERTIFIED`。各票装载单元身份与全部布局吻合，当前固定朝向和装入规则成立。53、80 的结论限于给定摆位，预约、车辆和开装机会须另证。 |
| 81 箱冻结摆位 | `CAPACITY_INFEASIBLE / HU_LIMIT`。81 大于规则硬上限 80，即使质量、体积足够，指定规则下整票无法上单车。 |
| 两个 0.6 m 正方体于 1 m 立方车体 | `GEOMETRY_INFEASIBLE_PROVEN / NO_AXIS_SEPARATES_HU_PAIR`。总体积 0.432 m³，20 kg 未超载。两矩形箱若互不穿透，必沿至少一条轴分离。每条轴要容纳的长度都为 1.2 m，排除了全部摆位。 |
| 重叠摆位、漏一箱的摆位 | `INVALID_LAYOUT / OVERLAP` 或 `WHOLE_ORDER_HU_SET`。证据限于给定提交，另一个布局可能成立。 |
| 三箱整票 `MISS` | 输出空布局的一侧为 `HEURISTIC_NOT_FOUND`。独立检查确认同一票、同一车型的坐标见证。故这次构造输出为空属于有限构造漏解。 仿真组完整输入（归档 `RUN_20261201_231000_serviceability/simulation/probe-02/inputs/orders.json`） · 尝试与布局（归档 `RUN_20261201_231000_serviceability/simulation/probe-02/raw/stage-results.json`） |
| 未枚举、未找到、超时、未运行 | `CANDIDATE_NOT_COVERED`、`HEURISTIC_NOT_FOUND`、`TIMEOUT`、`NOT_RUN` 表示上游搜索报告。没有见证或可验证的必要条件反证时保留其原状态。本批 `TIMEOUT` 为构造状态输入，未触发真实求解超时。 |
| 月台车次接续 | 拉取两车的预约、到场、开装、装毕、离场与具体资源绑定事件。首车班组和叉车在 77190 秒释放，月台与货位在 77790 秒释放。第二车 77400 秒到场、77790 秒开装，原时序通过。仅把第二车的装车和发车区间提前 390 秒，裁判在 77400 秒报告月台 1 重占。 两车原事件（归档 `RUN_20261201_231000_serviceability/simulation/probe-02/worlds/dock_shared/events.jsonl`） |
| 资源合成反例 | 前车封车期间的月台占用、两车班组冲突、班次降容、车辆未回场二次预约、预约提前量不足和越过发车截止均被定位。半开区间允许同资源释放后在同一时间戳重新获取。 |

## 全量始发证书与交叉复核

`check_dispatch_manifest` 以给定的全量必发清单为边界，要求出处独立的订单事实和车辆资料。票号集合必须与明确的义务集合相同，每张票只能分配一次。每趟依据源订单复算装载单元总数和最大单票数，验证所属线路、实际入库就绪、全量装入、容器身份、车辆线路资格，以及实际离场不超过全场截止和任何已供逐票截止。声明体积、质量与实际包络体积分别检查。要求提交长度、重量、体积、时标的单位合同及每个装载单元的形状、货类、不可压、承压和卸序字段。缺必要来源时返回 `INCOMPLETE_MANIFEST`。原 `check_schedule` 的 `SCHEDULE_CERTIFIED` 兼容保留，含义限于已供资源占用区间与声明，不可作为整票出库证据。 严格入口（历史引用 `experiments/serviceability/dispatch_manifest.py`） · 冻结 v2 配置与运行（归档 `RUN_20261201_231000_serviceability/certificate/manifest-v2/manifest.json`）

全量适配从两臂原始 `orders.json`、逐票及逐车导出、车辆目录和原事件逐键重建。预约、到车、入库、开装、装入、释放和离场均有相应原始行。未绑定到已供车次的预约或资源事件会阻断该适配。两组均按统一仿真时钟在 72000 秒开装，哈尔滨对照票在 72660 秒离场，兰州三箱票在 72720 秒离场，共同截止为 1987200 秒。两组车次和货位标识均来自原流水，分别通过证书。 原始订单（归档 `RUN_20261201_231000_serviceability/simulation/miss-economics-01/orders.json`） · 原构造组事件（归档 `RUN_20261201_231000_serviceability/simulation/miss-economics-01/normal/events.jsonl`） · 见证组事件（归档 `RUN_20261201_231000_serviceability/simulation/miss-economics-01/certificate/events.jsonl`） · 原始适配与复算入口（历史引用 `experiments/serviceability/manifest_run.py`）

| 红队改变 | 严格入口结果 |
| --- | --- |
| 过早开装、遗漏必发 B、用 1 格伪报覆盖 53 箱整票、空票表 | 旧局部占用均通过。严格证书分别报告 `ORDER_NOT_READY_AT_START`、`MISSING_REQUIRED_ORDERS`、`LARGEST_ORDER_HU_MISMATCH`、`EMPTY_OR_DUPLICATE_TRIP_ORDERS`。 |
| 重复分配、三箱票只提供两箱摆位、三箱票自报两箱、超出逐票截止 | 分别为整票唯一性、装入成员、行程装载计数、离场期限错误。 |
| 给定几何能装但声明整票体积超限 | 以 `DECLARED_VEHICLE_CAPACITY_EXCEEDED` 拒绝。车辆线路资质和布局容器标记另行核对。 |
| 位置 `x=-8×10⁻⁸ cm`、纳米取整可掩盖的微小穿透、近分轴阈值 | 第一项冻结复验、后两项单元测试。高精度无容差与参照现行数值容差的两次核验不一致时返回 `MEASUREMENT_INDETERMINATE`，保留几何状态的不确定性。 |

高精度检查保留数据中可表达的十进制数字，使用两个整数口径识别数值敏感性，暂未证明覆盖正式浮点检查的所有临界情形。单位标签在合同时明示，标签写错而数值本身仍看似合理时仍需源量测或签认澄清。此证书证明两条冻结轨迹在所供始发义务和资源模型下成立。它不审未披露的竞争预约、真实月台签认、末端签收、经营门槛或成本，脱离该范围时只保留相应局部证据。 负控原报告（归档 `RUN_20261201_231000_serviceability/reviewer/challenge-01/findings.json`） · v2 逐例结果（归档 `RUN_20261201_231000_serviceability/certificate/manifest-v2/raw_results.json`）

## 接口与适用范围

核心实现只使用 Python 标准库，没有导入正式装箱、布局校核或资源检查。货物和布置沿用原有单位字段，入口将长度转为整数纳米、质量转为整数克，按整数做边界、碰撞、重心、面接触和承托计算。纵、横向货物重心区间与当前明示规则一致，使用整数力矩交叉相乘，限值容差 1 纳米。质量值偏离克网格超过 0.0001 克返回输入错误。现场测量误差另行处理，无法用数值容差吸收。与正式浮点检查的微小差异区间尚未做全域一致性证明。 独立实现（历史引用 `experiments/serviceability/independent_certificate.py`） · [现行条款参考](../../warehouse_execution/competition_docks/economic_20h/constraints.py)

- `check_geometry(orders, placements, truck, selected_order_ids=None)` 从完整票集合获取预期装载单元，检查单车整票、同线、证书单元集合与货物声明件数/质量、固定方向、编号与顺序、车体边界、非重叠、装入直线干涉、卸货先后、全覆盖承托、累积祖先承压及重心。选定组有标量上限或确定不可分离证据时先给证明。支持当前普货长方体，声明其他货类或形状时返回输入错误。证书的装载顺序由明确的 `load_seq` 确定，独立于输入数组行序。
- `classify_outcome(orders, truck, *, placements=None, selected_order_ids=None, search_status='NOT_RUN')` 同时用于已知搜索结果和给定解。几何反证目前只覆盖单件在给定方向超净空或保留段，以及一对箱体在所有轴无法分离。对其余任意布局搜索失败保持未知。没有实现完整精确三维搜索。聚焦测试另核过两层互补重心的反例，单件满长底箱重心不合格，但加合法上箱后合格，不能把带重心条件的不可行性直接传给超集。
- `check_schedule(trips, capacities, ...)` 检查记录中的具体车辆、预约到场时间、循环和复用、月台／班组／叉车／暂存的半开占用以及截点。正常开装、装毕、封车默认遵守 30 秒送首件、每件 30 秒、600 秒封车。班组、叉车在装毕释放，月台、暂存格在离场释放。默认班组容量在获取资源时检查，已开工作业可以跨班次。设置 `capacity_policy='continuous'` 可检验持续容量的替代假设。车辆资质与线路月台绑定只有在输入提供时才能复核。排程没有附带的闲置预约、到货和放行门槛应从独立日志另审。

## 复算

在工作台根目录运行以下命令。运行产物须指定新的路径。

```powershell
$batch = 'artifacts/research-initiative/RUN_20261201_231000_serviceability'
python -B -m experiments.serviceability.certificate_run --out "$batch/certificate/recheck" --simulation "$batch/simulation/probe-02"
python -B -m experiments.serviceability.manifest_run --out "$batch/certificate/manifest-v2-recheck"
python -B -m unittest discover -s tests -p 'test_serviceability_*.py' -v
```

`certificate/verified` 是旧版几何与局部资源运行，保留原始快照、31 项结果及早期失败记录。`certificate/manifest-v2` 单独封存新版源码和 16 项冻结输入，均在同一次 10 秒预算内通过，证书执行耗时 0.015 秒。合并的 23 项聚焦测试覆盖两版，包含压低车载量、空票或重复票、未齐货、缺属性、容器不符及数值临界。另复算了落盘的 16 个结果，核对 12 个输入与 5 份源码快照哈希，并验证旧证据与自有清单字节一致。 旧局部证书（归档 `RUN_20261201_231000_serviceability/certificate/verified/manifest.json`） · v2 冻结输入（归档 `RUN_20261201_231000_serviceability/certificate/manifest-v2/cases.json`） · 合并聚焦测试（归档 `RUN_20261201_231000_serviceability/certificate/manifest-v2-tests.log`） · v2 数值复算（归档 `RUN_20261201_231000_serviceability/certificate/manifest-v2-recount.log`） · v2 证据索引（归档 `RUN_20261201_231000_serviceability/certificate/manifest-v2-claims.csv`） · 数值与适配试运行（归档 `RUN_20261201_231000_serviceability/certificate/pilot-tests.log`） · 旧序列化复算失败（归档 `RUN_20261201_231000_serviceability/certificate/serialization-pilot.log`）

本批核验的是给定证书和已有受控仿真，未运行新联合调度、未改正式规则、未核验企业现场装车或经营费用。后续测量可避免成本时，先固定现场签认的暂存、拆票、外协、资源与截止口径，通过几何和资源证书的对照才可计作救回服务机会。 断言与证据索引（归档 `RUN_20261201_231000_serviceability/certificate/claims.csv`） · 哈希校验及复算（归档 `RUN_20261201_231000_serviceability/certificate/evidence-validation.log`）
