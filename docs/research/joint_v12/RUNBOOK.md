# 联合优化研究运行与恢复

## 最小算例

在研究分支根目录使用 Python 3.10。安装依赖时使用 `python -B -m pip install -r experiments/joint_research/requirements.txt`。要求 shell 能运行 Git。下列 PowerShell 命令运行合成示例的联合策略 `J`，为每次运行生成独立目录。

```powershell
$batch = Join-Path 'artifacts/joint-research' ('RUN_' + (Get-Date -Format 'yyyyMMdd_HHmmss_fff') + '_example')
$repeat = $batch + '_repeat'
New-Item -ItemType Directory -Path "$batch/specs" | Out-Null
Copy-Item -LiteralPath 'tests/fixtures/joint_example_case.json' -Destination "$batch/specs/synthetic-example.json"

python -B -X utf8 -m experiments.joint_research.runner validate reference/joint_research/example_world.json
python -B -X utf8 -m experiments.joint_research.runner case $batch synthetic-example "$batch/specs/synthetic-example.json" --input reference/joint_research/example_world.json
python -B -X utf8 -m experiments.joint_research.reproduce $batch synthetic-example $repeat
python -B -X utf8 -m experiments.joint_research.independent_audit $batch --glob synthetic-example --out "$batch/review/independent.json"
```

`raw/synthetic-example/metrics.json` 记录原票、装载单元（HU）、交接和费用。该算例在本次分支检查中得到 5/5 票按时完成、13/13 HU 交接、5 趟、现金费用 4,401,700 分。复跑的输入、事件、分配、布局、决定、结案、费用与业务指标均一致，`comparison.json` 的 `business_outputs_match` 为 `true`，独立审查为 `PASS`。复跑忽略计时与进程内存等性能值。运行日志可能记录本机程序路径，请将运行目录保留在本地。

可选的提案解释命令把本例的兰州决策写入同一批次。回放可直接查询函数，或按[回放手册](replay.md)启用隔离后端。

```powershell
python -B -X utf8 -m experiments.joint_research.proposal_trace --world reference/joint_research/example_world.json --method J --line 兰州 --output "$batch/proposal.json"
python -B -X utf8 -c "import sys; from pathlib import Path; from workbench.joint_research.replay import query; print(query({}, Path(sys.argv[1])))" $batch
```

研究及前置因子实验的离线聚焦测试如下。回放的 2 条 HTTP 测试会启动额外的本地服务，需要单独按[回放手册](replay.md)运行。

```powershell
python -B -X utf8 -m pytest -p no:cacheprovider -q -k 'not real_backend and not through_backend' tests/test_joint_scenarios.py tests/test_joint_packing.py tests/test_joint_execution.py tests/test_joint_historical.py tests/test_joint_independent.py tests/test_joint_proposal_trace.py tests/test_joint_replay.py tests/test_cost_loading_factorial.py
```

## 受控输入与原批次复验

| 入口 | 依赖与可运行范围 |
| --- | --- |
| 场景生成与最小算例 | 从源码生成合成输入，或直接用仓库内的 `example_world.json` 和包装模板。可运行联合仿真、检查、提案解释和回放。 |
| 历史三日合同迁移 | 只接受原三日归档经 SHA-256 固定的输入文件。使用[历史迁移说明](data_historical.md)指定路径，仓库内合成测试覆盖适配语义。 |
| 前置成本与装载因子实验 `experiments/cost_loading/run.py` | 历史完整流程依赖原三日和 21 天批次的本地 `raw/isolated.sqlite3`、执行配置和相应账本，以及旧诊断批次的证书。脚本按检出根的 `artifacts/` 路径定位受控输入。仓库可直接运行 `tests/test_cost_loading_factorial.py`，验证容量下界和失败回退。 |
| 原联合研究冻结归档 | 原 `RUN_20261125_222234_joint` 的数据、模型运行快照、逐件及逐车账本、矩阵和报告由本地保管。执行计划见[研究检查点](PLAN.md)。以下命令仅对获准访问该归档的人适用。 |

原冻结批次的基准 Python 为 3.10.11。机型、单核绑定及依赖版本记录在该批次的 `environment.json`，以保存的逐文件摘要确认实际冻结源码。设置 `$studyDir` 指向已有授权的完整本地批次。不同机器、源码版本或换行格式可能导致身份校验失败，按原批次匹配冻结快照。

```powershell
$studyDir = (Resolve-Path -LiteralPath '<本地已授权的原联合研究批次目录>').Path
```

### 四线闭环与同一输入的五方法

下面的五方法使用已登记的普通开发参数重新生成场景。每次采用新的输出目录，保留相同外生输入、完整账本、真实开装和交接时间、失败与内存。已有批次和新结果可并列查看。

```powershell
$trialDir = Join-Path 'artifacts/joint-research' ('RUN_' + (Get-Date -Format yyyyMMdd_HHmmss) + '_repeat')
New-Item -ItemType Directory -Path "$trialDir/logs" | Out-Null
$jobs = @(Get-Content -Raw -Encoding utf8 "$studyDir/confirmed-validation.json" | ConvertFrom-Json)
$sampleJobs = @($jobs | Where-Object { $_.spec.world.family -eq 'normal' -and $_.spec.world.seed -eq 1013 })
ConvertTo-Json -InputObject $sampleJobs -Depth 15 | Set-Content -Encoding utf8 "$trialDir/five.json"
python -B -X utf8 -m experiments.joint_research.runner matrix $trialDir "$trialDir/five.json" repeat --guard 90
```

同一入口接受完整矩阵。复现 24 月台和字段开发实验可将最后一行参数中的 `"$trialDir/five.json"` 换成 `"$studyDir/special.json"` 并选择不同的新目录。模拟日到货停止后继续处理在途和尾货。生成器用对象、周期和用途分流的随机数；轨迹内每种方法有自己的执行器、资源日历与缓存。待运、取消、异常都保存在轨迹中。

### 冻结轨迹、费用和独立重算

从 `freeze.json` 可读取所有最终规格及 SHA。复跑一条冻结样本会再校验运行代码/规格，按完整业务输出对比（含逐项账单、事件、分配和布局）。个人复跑需用新的输出目录。

```powershell
$repeatOne = Join-Path 'artifacts/joint-research' ('RUN_' + (Get-Date -Format yyyyMMdd_HHmmss) + '_one')
python -B -X utf8 -m experiments.joint_research.reproduce $studyDir final-four-normal-41001-accurate-mixed-j $repeatOne
```

每个 `raw/<case>/` 下，`manifest.json` 指向输入、源码与费率，`costs.csv` 保存对象、付款方、事件、时段、计费数量和整数分。压缩 JSONL 包括 `events`、`allocations`、`plans`、`decisions`、`order_results`、`cycles`。相邻目录 `tables` 保存五组对照、逐轨迹配对差和最差/最好例的分项账。模板继承与字段来源见 `data_contract.md`。

批次完整时可重算主要表格。独审输出需使用未占用的新文件名。跨场景分析和原始校验独立实现。

```powershell
python -B -X utf8 -m experiments.joint_research.main_analysis $studyDir
python -B -X utf8 -m experiments.joint_research.independent_audit $studyDir --frozen --out "$studyDir/review/new-independent-check.json"
python -B -X utf8 -m experiments.joint_research.field_scale_report $studyDir --phase frozen --development special.json
```

### 审阅一次放行的提案

[提案解释器](proposal_trace.md)可按线路、时刻或车次重建当时可见的请求、预设及反馈提案、报价、装卸需求和预计交接时间，再与实际执行对应。它使用归档求解快照和已有装箱缓存，在回放中核对开启解释前后的业务输出。开发示例中哈尔滨 TR000011 有34个备选，12个实际评估、两次反馈，最后采购13.75米车、运输16个HU。研究实现按线串行处理同分钟的多个决定，前一承诺会改变后一条线的可用资源。每线0.4秒为规划限额，整场同分钟决策还单独计时。网点拥堵导致的实际等待在执行和账本中核算。

### 工作台回放

隔离工作台在 `LOADAGENT_JOINT_REPLAY` 指定已完成批次时提供只读回放。研究 JSON 接口 `/api/research/joint-replay`、目录 `/api/research/joint-replay/catalog`、中文页面 `/api/research/joint-replay/view`。页面可选轨迹、专线和模拟分钟，查看原单余量、装卸安排、费用与现场待核验条件。实际临时端口与验证证据见同目录 `replay.md`。每日工作台的启动方式和经营规则见[日常基线说明](../../../README.md#loadagent-独立展示工作台showcase-workbench)。

### 研究迭代、恢复与回退

- 项目进度与恢复依据见[研究检查点](PLAN.md)。先看 `budget.jsonl` 末条记录与正在运行的子进程。仍在运行时等待其落账。进程异常中断则保存日志与部分产物，核实退出、耗时并登记后，使用新批次/运行 ID 复核。原运行文件保留。
- 继续已冻结且中断在两次正常运行之间的矩阵使用 `python -B -X utf8 -m experiments.joint_research.frozen_run $studyDir --guard 90`。入口会核验规格和源码，跳过已经成功结案的轨迹。任何校验失败都显式返回。
- 数据导入沿用相同合同。对来源未核实的拆分、站序、车型载荷、操作许可及信息获知时间进行补录或人工复核。货物模板的现场取数顺序、敏感性证据及失败例见专题报告。
- 回退时关闭独立回放服务，使用原工作树的日常入口。可审阅的研究差异和新增模块保存在隔离树，日常系统的部署、数据迁移与策略切换由各自审批决定。

