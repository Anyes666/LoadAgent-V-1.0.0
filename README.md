# LoadAgent · 智能配积载 Agent 决策辅助系统开发与验证

一票零担货到了临沂始发仓。**今天先发，还是再等一批？叫多大的车？哪几票能一起走？按什么顺序装得下？能否按时离场，费用是多少？** LoadAgent 把这五个问题放在同一条作业时间线上，供调度员复盘，也供团队在相同订单上比较策略。

当前交付是本地仿真工作台、独立业务演练和研究环境。可复算的结果包括订单履约、占用与等待、三维装载、车费和模拟贡献。尚无企业上线或实际净节省的证据。默认调度由本地算法执行，智能分析页单独选配。

[系统架构与算法](系统架构与算法说明.md) · [业务术语](CONTEXT.md) · [工作台开发指南](docs/工作台开发指南.md) · [28 线全过程](docs/operations/README.md) · [企业统计](datasets/enterprise/README.md) · [研究总览](research/README.md) · [协作规范](CONTRIBUTING.md)

## 第一次接手

**先看业务，无需安装。** 克隆后双击[临沂 28 线业务演练](docs/operations/临沂28线业务演练.html)，选“长春补货示例”。预约 30 票，到车前补 1 票，复核后开装，再加 1 票。最后应发出 31 票，另 1 票留给下车。改选“五线争台示例”，看封车占台如何让第五辆车等待。GitHub 网页查看 HTML 时先下载原文件。

**再跑工作台。** 在有仓库访问权的 Windows 电脑上打开 PowerShell。建议在短路径下新克隆。交接环境为 64 位 CPython 3.10.11、Node.js 24.18.0、npm 11.16.0、Git。请使用有权限的个人账户进行 Git 认证。下列命令不需要激活脚本或修改 PowerShell 执行策略。

```powershell
git clone https://github.com/Anyes666/LoadAgent-V-1.0.0.git LoadAgent
cd LoadAgent
py -3.10 -m venv .venv
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install -r requirements-dev.txt
& $py -m pip check
npm ci
npm run build
& $py -B -X utf8 experiments/team_handoff/verify.py
& $py -B launch.py --check
& $py -B launch.py
```

如果系统只有 `python`，先确认 `python --version` 为 3.10 系列，再将 `py -3.10` 换成 `python`。后续可直接执行 `.\.venv\Scripts\python.exe -B launch.py`。原入口 [启动独立展示工作台.bat](启动独立展示工作台.bat) 使用当前 PATH 的 Python，需在已安装依赖的环境中运行。PDF 导出与部分浏览器测试需要本机 Google Chrome。无需云主机或 API 密钥即可开始配载。

1. 打开 [本机前端](http://127.0.0.1:8611/)（后端 8612），选择 **任务管理 → 新建任务 → 使用构造示例 → 开始配载**。也可以导入[30 票示例](templates/四方向实验订单示例.xlsx)。
2. 等待独立复核通过，确认 30 票全部发出。点 **保存到作业档案**，再从档案查看作业过程、单车装载和经营分析。新克隆会建立本机运行目录，初始没有其他人的任务。首次打开仓储仿真时，只有当前库同时含预设数据集和对应的活动任务才会恢复演示。已有的档案链接可直接打开。
3. 换用[四方向 73 票](datasets/four_direction/四方向_73票.xlsx)检查重轻搭配，用 3、7、21 天输入研究跨日积压。记录输入版本、规则、策略、时域与未发票，先固定同一批货再比较费用。
4. 如端口被旧工作区占用，可先完成离线检查。一次只启动一份日常工作台，退出时在所属终端按 Ctrl+C。请勿把旧机的数据库、密钥或虚拟环境复制到仓库。

## 一班货物怎样变成一张发车清单

| 作业环节 | 日常工作台的判定 | 实现或核验位置 |
| --- | --- | --- |
| 开单、扫描入库 | 按票合并多行装载单元。订单未入库时只能用于预告，同票同车，整票运费只计一次 | [输入契约](workbench/competition/input.py) |
| 分线集货 | 兰州、哈尔滨、沈阳于洪、长春各绑定一个月台。看本线已到货物，优先可服务的早到整票，再补重货或轻货 | [比赛入口](src/CompetitionRun.tsx) · [调度内核](warehouse_execution/competition_docks/economic_20h/) |
| 选车和预约 | 比较 6.8、9.6、13.75、17.5 米车型。默认按需叫社会车辆，模拟响应 30 分钟。预约前先判断是否值得叫车并试装，车辆到场后重新核对 | [车型和报价](warehouse_execution/competition_docks/economic_20h/fleet.py) |
| 复核与开装 | 重量或容积利用率至少 50%，同时预计贡献至少 3,000 元，或最早入选票入库满 20 小时。仍须车到、月台与班组可用、三维布局可行、来得及发车 | [经营放行](warehouse_execution/competition_docks/economic_20h/pricing_gate.py) |
| 供货、装车、离场 | 每车至多 80 个单元，循环使用至多 4 个周转货位。车辆到场后前 30 分钟免等，之后每小时 120 元。装毕至离场 600 秒 | [事件和费用账本](warehouse_execution/competition_docks/economic_20h/shared_sim.py) |
| 复盘与比较 | 单车贡献为已装整票运费减模拟报价和已计车辆等待费。全局还要看截止仍在等待的车、未发票和时效。未包含全部经营成本 | [独立复核](warehouse_execution/competition_docks/independent_check.py) · [指标投影](workbench/competition/replay.py) |

日常新任务保存 `S1_BATCH_V2`、`ECONOMIC_20H_V1`、`UNLIMITED_SOCIAL`。**20 小时是经营放行条件。** 日常工作台的 21 天输入另留 48 小时统一收尾。28 线演练则从每票首次入库扫描起算 48 小时，要求车辆离场。两种时钟不可互换。通用调度的 `S1`、`COST_NATIVE`、`COST_V2` 使用独立的双表契约，见[兼容入口](docs/工作台开发指南.md#32-通用调度与兼容入口)。

## 按研究问题选择环境

| 要研究的问题 | 独立入口 | 范围与限制 |
| --- | --- | --- |
| 多个方向如何共享月台，预约后还能否补货 | [28 线规则与业务过程](docs/plans/LoadAgent_大创28条专线业务与装车规则_20261225.md) · [参数和交接示例](docs/operations/README.md) | 28 个方向、46 个候选交接标签、4 个共享月台。25 个方向使用分时汇总，3 个采用假设到货。页面调用 279 份预计算布局 |
| 仓内设备怎样交接一托货 | [离线三维演示](experiments/linyi_demo/offline/设备交接三维联调.html) · [AnyLogic 工程](experiments/linyi_demo/anylogic/LinyiAutomatedHub.alp) · [自动化仓复算](docs/research/TEAM.md) | 正常教学班次 40 票、46 托、369 件，另含扰动与核算场景。运行模型需要相应软件，阅读离线页面和核算账本可单独完成 |
| 几何、通行和设备占用如何影响吞吐 | [仓储执行内核](warehouse_execution/README.md) · [冻结几何和路径](tests/fixtures/warehouse_execution/p0/) | 独立场景运行、恢复与回放，使用独立输出目录 |
| 可见余货是否足以改变发车 | [单线策略与反例](docs/single-lane/README.md) · [历史证据](docs/evidence/README.md) | 468 A/B 的 9 个不可回补车额只适用于该组研究。468B 的最少未发票数仍在 3 至 4 票之间 |
| 自己组车和向专线买舱位如何比较 | [临沂仓配仿真](docs/research/linyi-simulation/README.md) · [12 线核算](experiments/linyi_public_case/README.md) | 在相同订单义务下分开计算收入和采购。应验证舱位可得性、未发尾货和新增成本 |
| 如何对比叫车、补货和时效保护 | [Sandcovery 实验环境](docs/sandcovery/README.md) · [结果和重建工具](docs/sandcovery/results/README.md) | 回收快照有 48,901 组不同合成输入、238,333 次完整策略仿真。另存重复试跑及未通过的 46 组。可离线复算 |
| 多专线、多网点、拆票与调度如何联合优化 | [research/joint-v12 分支](https://github.com/Anyes666/LoadAgent-V-1.0.0/tree/research/joint-v12) | 独立分支保留研究后端、提案、复核与只读回放。请在独立目录按分支说明运行 |

[![临沂合成教学班次中龙门接管托盘的三维画面](docs/research/linyi-simulation/gantry.png)](experiments/linyi_demo/offline/设备交接三维联调.html)

## 数据与既有研究

- [企业历史统计与数据字典](datasets/enterprise/README.md)涵盖 R32、R33 的到货、货物、登记发车、费用和时效。30 个分布、595 个统计格，合并小组并取整。R33 是 R32 的子集。跨表重复统计同一批票，不能累加为新样本量。
- [四方向校准与工作簿](datasets/four_direction/README.md)保留分时和货物分组信息。73 票、7 天和 21 天由分组重新生成，3 天为已有合成计划。7 天与 21 天重叠。旧档案中直接用企业逐票回放得出的费用差无法在这些新样本上等值重现。
- [通用合成实验库](datasets/synthetic/README.md)提供 11 个工作簿、100 个开发及验证场景和两套车池。请按各自输入契约使用。企业原单、可回查的旧脱敏行、私有映射、数据库和受限评测集留在受控环境。
- 从[早期预测与 S01](research/early_history/README.md)到 [R01–R33 研究总览](research/README.md)，查各轮设问、对照、结果、未触发与未解决项。另有[滚动发车、三维试装和临沂文献资料](docs/history-1213/00_从这里开始.md)、[历史验收与失败例](docs/evidence/README.md)、[历版文档索引](docs/INDEX.md)。

## 协同开发

从最新的干净 `main` 创建个人分支。先按[项目准则](AGENTS.md)确认改动属于日常入口还是研究实验。新研究放入 `experiments/<主题>/`，小型共享输入放 `tests/fixtures/`，本机结果按[实验记录规范](artifacts/README.md)另存。需要同时查看联合优化时，可从克隆根运行以下命令。

```powershell
git switch -c feature/my-experiment
git worktree add --detach ../LoadAgent-joint origin/research/joint-v12
```

安装 Google Chrome 并完成前端构建后，可执行 `.\.venv\Scripts\python.exe -B -X utf8 tests/team_first_run_browser.py`。浏览器在临时端口和独立数据库中检查空库首开、30 票配载、归档和链接刷新。

日常校验脚本会检查合成数据清单、企业统计、四个工作簿、28 线页面重建、30 票隔离归档、仓储和教学模型。需要复算研究时再运行下方命令。会核对历史结果表并用 120 票实际跑五种策略，需至少 5 GiB 可用磁盘和干净的引擎源文件。不会申请云端资源。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 experiments/team_handoff/verify.py --research
```

提交前在合并请求中说明输入、基线、规则版本、随机种子、测试和未覆盖范围。依赖受控原档、历史数据库或额外软件的用例可能跳过，保留跳过原因。旧批次名供追溯。当前说明优先查[系统架构与算法](系统架构与算法说明.md)及对应源码。
