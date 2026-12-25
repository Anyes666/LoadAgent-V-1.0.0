# LoadAgent v1.2 联合优化研究

`research/joint-v12` 基于 `main` 的 `27514a7`。分支提供多专线、多网点和订单级拆分约束下的配积载与调度联合优化，覆盖场景生成、执行与费用账本、五种研究对照、独立复核、提案解释与只读回放。研究规则和算法由独立的 Python 包及实验入口使用。日常策略由后文工作台入口说明。

### 开始复现

从研究分支的仓库根目录使用 Python 3.10。已安装依赖后，以下命令校验仓库内 4 线、5 票、13 个装载单元（HU）的合成输入。

```text
python -B -m pip install -r experiments/joint_research/requirements.txt
python -B -X utf8 -m experiments.joint_research.runner validate reference/joint_research/example_world.json
```

继续执行[最小算例、复跑、审计和回放](docs/research/joint_v12/RUNBOOK.md)，可从干净检出离线运行联合策略、查看费用、对比业务输出并独立复核。样例使用合成货物和模拟费率。企业原始数据、可识别衍生数据、业务数据库、历史三日和 21 天输入及冻结实验原始产物由受控本地保留。

| 继续工作 | 入口 |
| --- | --- |
| 研究目标、里程碑和原批次结论 | [v1.2 任务书](docs/LoadAgent_Codex_科研与工程执行任务书_v1.2.md) · [执行方案与历史检查点](docs/research/joint_v12/PLAN.md) |
| 场景输入、模板和历史来源 | [场景数据契约](docs/research/joint_v12/data_contract.md) · [受控历史迁移](docs/research/joint_v12/data_historical.md) |
| 联合策略、装载和调度执行 | [方法与对照](docs/research/joint_v12/method.md) · [三维装载](docs/research/joint_v12/packing.md) · [执行与账本](docs/research/joint_v12/execution.md) · `workbench/joint_research/` |
| 证据检查、提案和回放 | [独立审查](docs/research/joint_v12/independent.md) · [提案解释](docs/research/joint_v12/proposal_trace.md) · [回放接口](docs/research/joint_v12/replay.md) |
| 前置成本与装载因子实验 | `experiments/cost_loading/` · [输入和复验范围](docs/research/joint_v12/RUNBOOK.md#受控输入与原批次复验) |

## LoadAgent 独立展示工作台（showcase-workbench）

> 状态为 SIMULATION，用于演示和研究验证。项目规则见 [AGENTS.md](AGENTS.md)，详细开发流程见 [CONTRIBUTING.md](CONTRIBUTING.md)。

日常工作台以 `main` 为开发基线。以下说明适用于该基线中的产品入口。

| 查找内容 | 入口 |
| --- | --- |
| 启动 | `启动独立展示工作台.bat`，前端 8611，后端 8612 |
| 产品与算法 | `src/`、`workbench/`、`engines/`、`v2-native/` |
| 现行系统说明 | [系统架构与算法说明](系统架构与算法说明.md)，包含功能实现、数据与程序入口，随获批稳定版本更新 |
| 实验记录与可复用脚本 | [实验记录指南](artifacts/README.md)，实际新增的可复用脚本放 `experiments/<主题>/` |
| 计划 | 执行中的任务在本地 `.Codex/plans/`，长期设计和决策在 `docs/plans/` |
| 数据、验收与归档 | 活跃业务库在本地 `runtime/`，验收产物在 `acceptance/`。见 [稳定版本审批与留档](CONTRIBUTING.md#稳定版本审批与留档) 和 [历史归档索引](docs/workspace-archive.md) |

企业原始数据在工作台外的受控位置。逐行来源映射、历史回放和历史大样本由本地持有。算法来源清单记录本地迁入的来源与校验值，其中部分历史车辆数据为本地资料。可使用仓库内的构造订单示例验证新任务。

### 四方向比赛任务

打开「任务管理 → 新建任务」，选择订单数据集，点击「开始配载」。六页展示工作台的新任务统一执行**成本驱动的动态集货配载**。底层使用整票配载策略 `S1_BATCH_V2` 与经营集货规则 `ECONOMIC_20H_V1`，两个版本标记随结果保存，默认运力场景是 `UNLIMITED_SOCIAL`。既有档案与待保存结果保留各自的策略记录。

经营集货使用同线路已入库订单补配重货与轻货。重量或体积达到车辆容量的 50%，且整票运费扣线路车型报价和已产生车辆等待费后达到 3,000 元，可以提前开装。最早一票入库满 20 小时也可放行。开装还要满足策略、车源、月台、整票及三维装入约束。单车最多 80 个装载单元，最多循环使用 4 个周转货位。当前单程仿真报价 `LINYI-MARKET-20261119-v1` 按线路里程与车型公里单价计算。[系统架构与算法说明](系统架构与算法说明.md)

经营规则要求可计算订单的整票收入精确到分。保存后可在经营分析查看单车运费、车费、等待费和贡献，在作业过程查看实际开装理由。贡献仅扣除模拟运输与车辆等待费用。历史任务按已存结果回放。

---

## 1. 项目简介

这是 LoadAgent 当前的日常开发工作台，用于把货物到场、车辆到场、调度决策、仓储作业、三维装载和归档导出串成一条可演示的链路。

| 项 | 说明 |
|---|---|
| 前端 | React 19 + TypeScript（strict）+ Vite，端口 **8611**；Three.js 三维场景 |
| 后端 | **Python 标准库 `http.server.ThreadingHTTPServer`**，端口 **8612**；无 Web 框架 |
| 数据 | 业务、仓储、事件和会话 SQLite，以及比赛运算互斥库，均位于 `runtime/` |
| 调度 | 日常新任务采用 `S1_BATCH_V2` 和 `ECONOMIC_20H_V1`。通用调度支持 `S1`、`COST_NATIVE`、`COST_V2` |
| 界面 | 运输计划、仓储仿真、作业过程、装载分析、车辆装载、作业档案 |

日常工作台前端使用 8611，后端使用 8612，运行数据位于 `runtime/`。研究运行使用独立目录及数据库。

**职责边界**：调度算法负责订单、车辆和时间决策；三维装载与规则引擎负责验证方案；Agent 只做工具组织、证据解释和人工处理提示，**不改写确定性计算结果**。本工作区对原生算法只读。

---

## 2. 快速开始

### 2.1 前置条件

- Python 3（命令行 `python` 可用）。后端不依赖 Flask / FastAPI / uvicorn。
- Node.js 和 npm。Vite 声明的 Node 范围是 `^20.19.0 || >=22.12.0`。启动器按 `LOADAGENT_NODE_BIN`、已验证系统路径、PATH 的顺序解析。运行 `python -B launch.py --check` 可检查本机环境及端口。
- 本地 Chrome / Chromium：UI06 原生 PDF 导出与浏览器验收脚本需要。
- **本地算法**：通用 S1 / COST_NATIVE 走 `engines/native/`，新任务走 `engines/competition/`，COST_V2 走 `v2-native/`。
- 智能分析页（可选）需要 DeepSeek 配置，见 5.4。不配置时其余功能不受影响。

### 2.2 首次安装

在工作区根目录执行：

```text
npm ci
python -B -m pip install -r requirements.txt
npm run build
```

`npm run build` = `tsc --noEmit && vite build && npm run build:offline`，产出 `dist/` 与 `assets/offline/viewer.js`、`viewer.css`。

### 2.3 启动

双击 `启动独立展示工作台.bat`，或执行：

```text
python -B launch.py
```

`launch.py` 先探测 8611/8612：已有同源服务时只打开浏览器，不会重复拉起；端口被未知进程占用时直接报错退出，**不停止任何进程**。启动器按应用身份、源码根和业务运行根核验已存在的服务，补启动缺失的后端或前端。按 Ctrl+C 结束本次补启动的服务。`python -B launch.py --no-browser` 可用于后台验收。

后端可单独运行。完成构建后，可用以下命令在备用端口运行比赛模式，测试数据库和输出放在独立目录。

```text
python -B backend.py --port 18612 --ui-port 18612 --db acceptance/local-smoke/showcase.sqlite3 --with-ui --competition-only
```

在浏览器打开 `http://127.0.0.1:18612/`，使用构造订单示例。

### 2.4 健康检查

```text
http://127.0.0.1:8611/              首页
http://127.0.0.1:8612/api/health    {"app":"showcase-ui01","port":8612,"status":"ok"}
http://127.0.0.1:8611/api/health    经 Vite 代理，同样应返回 200
```

---

## 3. 使用方式

### 3.1 日常比赛任务

使用「任务管理 → 新建任务」，导入四方向实验订单模板的 `.xlsx` 或选择已保存的订单数据集，点击「开始配载」。计算完成后点击「保存到作业档案」，即可查看运营指标、作业过程与单车装载。隔离验收可使用 `templates/四方向实验订单示例.xlsx`。

### 3.2 通用调度与兼容入口

下列步骤保留通用调度的数据契约和兼容流程，可在独立数据库上通过通用调度接口及相关测试验证。日常工作台的「新建任务」走第 3.1 节的比赛入口。

1. **导入计划**：上传一个 `.xlsx`，含「货物到场计划」与「车辆到场计划」两个 Sheet。可从 `/api/template` 下载基础模板（本地文件 `templates/LoadAgent_双Sheet计划模板.xlsx`）。
2. **预览校验**：查看货物明细、车辆明细、校验结果（阻断错误／警告按类分组，可展开 Excel 行号）。
3. **确认导入**：保存为独立数据集（`DS-…`），重复文件需显式选择「使用已有」或「创建新版本」。
4. **新建调度运行**：在向导中锁定策略（`S1` / `COST_NATIVE` / `COST_V2`），策略创建后不可变。草稿为 `DRAFT-…`，运行为 `RUN-…`。
5. **检查策略兼容性**：导入页点击“检查三种策略”，按当前数据和受控预设展示逐策略问题。S1 检查采用确认参考计费后的输入条件，正式运行在向导中确认。点击对应策略配置运行时自动绑定当前已保存数据集。
6. **预检 → 启动**：预检返回 `available` 与 `issues[{code,message}]`，不执行求解；通过后启动，接口返回 202，任务在隔离子进程中执行，可用运行详情面板查看进度。
7. **查看结果**：六页分别看仓储仿真、作业事件、智能分析、单车装载三维、运行档案。
8. **归档导出**：PDF、八表 XLSX、UTF-8 CSV、单文件离线 HTML、ZIP，产物在 `exports/ui06/`。

#### 通用调度的运行前置条件

- `reference_economics_confirmed` 必须为 `true`（`adapter.py:111`）。
- 参考计费只对登记为 `SYNTHETIC_DEMO` 的合成计划开放；企业计划需补充费用证据契约（`adapter.py:112`、`dispatch_config.py:130`）。
- `dispatch_config.default_config()` 的通用配置初始值为 `S1`、确认位 `False`、`load_seconds=3`、`departure_seconds=10`、`horizon_seconds=3600`、`auto_accept=False`。通过通用向导创建运行时显式选择策略。
- COST 系列的受控预设只供已登记合成计划使用（`dispatch_config.py:62`）。

### 3.3 离线回放

`npm run build:offline` 生成 `assets/offline/viewer.js` + `viewer.css`（IIFE，无 Node 运行时依赖），供单文件离线 HTML 回放使用。`src/OfflineViewer.tsx` 是入口。

### 3.4 独立子系统：仓储执行内核

`warehouse_execution/` 是自带 README 与依赖声明的独立包，从工作区根运行：

```text
python -m warehouse_execution run --scenario tests/fixtures/warehouse_execution/b.json --p0 <冻结P0目录> --output <新证据目录>
python -m warehouse_execution replay --run <新证据目录>
python -m warehouse_execution resume --run <新证据目录>
```

完整用法与 P1-D 容量诊断见 [`warehouse_execution/README.md`](warehouse_execution/README.md)。

---

## 4. 目录结构

### 4.1 分层总览

| 路径 | 用途 | 关键入口 |
|---|---|---|
| `启动独立展示工作台.bat`、`launch.py` | 启动编排 | `launch.py:12-29` |
| `backend.py` | HTTP API 总入口、路由分派、Origin 校验、24 MiB 请求上限 | `backend.py:298`, `:361-363`, `:415` |
| `src/` | React + TS 前端；`main.tsx` 承载六页导航与导入，`navigation.ts` 为 hash 路由 | `src/main.tsx:37`, `:200-235` |
| `src/assets3d/`、`src/centre3d/` | 三维资产**唯一实现**在 `src/assets3d/`；`src/centre3d/assets3d/` 五个文件已改为兼容转发桩；`centre3d/` 另含 `world.ts`、`replay.ts`、`contactShadow.ts` 等场景与回放 | 2026-11-13 资产库合并 |
| 顶层 `*.py` | API、启动器与待分批整理的后端模块 | 见 4.2 |
| `workbench/` | 已按职责归并的新任务与 COST_V2 后端 | `competition/`、`cost_v2/` |
| `engines/` | 版本固定的本地算法及来源哈希清单 | `engines/manifest.json` |
| `v2-native/` | **COST_V2 专用**原生算法隔离副本 | `dispatch_config.py:24-26` |
| `warehouse_execution/` | 独立仓储执行内核（自带 README + requirements） | `python -m warehouse_execution` |
| `reference/` | 静态契约 JSON：站点／费率／双月台／2000 票计划配置、数据集来源登记、血缘 | `reference/dataset_sources.json` |
| `runtime/` | SQLite、日志、`adapter/`、`dispatch/`、`scratch/`、`private/` | [数据库与职责](系统架构与算法说明.md#21-数据与持久化) |
| `artifacts/` | 实验与审计证据，新实验按 `artifacts/<主题>/RUN_YYYYMMDD_HHMMSS_<简名>/` | 见 [实验记录指南](artifacts/README.md) |
| `acceptance/` | 验收批次证据，按 `<主题>_<YYYYMMDD_HHMMSS>` | 各批次独立保存 |
| `experiments/<主题>/` | 可复用实验脚本，实际新增时创建 | 运行证据写入 `artifacts/` |
| `dist/`、`assets/offline/`、`exports/ui06/`、`assets/ui02-p0-r2/` | 主构建产物、离线回放、UI06 导出报告、设计图 | `vite.offline.config.ts:2` |
| `templates/` | 双 Sheet 导入模板 | `LoadAgent_双Sheet计划模板.xlsx` |
| `tests/` | Python 与 Node 测试、Playwright 浏览器脚本、夹具 | 见第 7 节 |
| `.Codex/plans/` | 本地执行计划 | 按任务保存 |
| `docs/plans/` | 长期技术方案与设计决策 | `docs/INDEX.md` |
| `docs/` | 文档索引、长期验收说明及冻结文档 | 见第 8 节 |

### 4.2 顶层 Python 模块分组

| 前缀 | 职责 |
|---|---|
| `adapter.py` + `adapter_worker.py` | S1 外部源码桥：能力探针、预检、输入转换、隔离子进程执行 |
| `dispatch_*.py` | 草稿／预检／运行／策略身份／安全校验／进度／轨迹／读取／worker |
| `cost_*.py` | COST_NATIVE 输入、设备、回放、runner |
| `cost_v2_*.py` | COST_V2 适配、协调、事件接入、滚动集货、场站配置 |
| `*_service.py` / `*_api.py` | `analysis` / `archive` / `loading` / `dispatch` 业务服务与子路由 |
| `backend.py`、`warehouse.py`、`event_index.py`、`run_management.py`、`dataset_management.py`、`archive_exports.py`、`deepseek_agent.py`、`prepare_lineage.py` | 单一职责主模块 |

### 4.3 两个 `src/`，别搞混

- 顶层 **`src/`** = 前端 TypeScript / TSX 源码，由 Vite 打包。
- Python 的 `src.loadagent` 由算法子进程从对应的本地引擎根导入。前端 TypeScript 位于工作台根的 `src/`。
- 两者**同名但完全无关**。新增 Python 代码时不要 `import` 顶层前端目录。

### 4.4 策略源码与版本身份

| 策略 | 算法源码根 | 依据 |
|---|---|---|
| 比赛任务 `S1_BATCH_V2` | 本工作区 `engines/competition/` | `workbench/competition/input.py`、`service.py` |
| `S1`、`COST_NATIVE` | 本工作区 `engines/native/` | `adapter.py`、`dispatch_config.py` |
| `COST_V2` | 本工作区 `v2-native/` | `dispatch_config.py:24,31` |

`adapter.source_root()` 默认使用 `engines/native/`。`LOADAGENT_SOURCE_ROOT` 可显式覆盖，`LOADAGENT_COMPETITION_EXPERIMENTS` 可为隔离复现覆盖比赛引擎根。

通用策略由 `dispatch_config.identity()` 对相关引擎及适配器源码逐文件计算 SHA-256，生成 `strategy_version`。实验记录另存实际 Git 提交和工作区改动证据，见 [实验记录指南](artifacts/README.md)。

### 4.5 数据与写入边界

- `runtime/showcase.sqlite3`：数据集、Run、草稿、绑定、输入快照。
- `runtime/warehouse.sqlite3`：仓储仿真与进度。
- `runtime/event_index.sqlite3`：事件索引。
- `runtime/agent.sqlite3`：智能分析会话（`deepseek_agent.AgentStore`）。
- `runtime/competition-gate.sqlite3`：比赛计算的跨进程互斥锁，由比赛任务服务管理。
- `runtime/adapter/`、`runtime/dispatch/`：每次运行的独立目录；`runtime/private/`：本地私有配置。

`adapter_worker.py:11-30` 与 `dispatch_worker.py:5-23` 用 `sys.addaudithook` 把子进程写入限制在单一 Run 目录内，并**禁止** `subprocess.Popen`、`os.system`、`socket.connect`。子进程内 `TEMP`/`TMP`/`LOADAGENT_OUTPUT_ROOT`/`MPLCONFIGDIR` 被重定向（`adapter_worker.py:9`、`dispatch_worker.py:29`）。这是硬边界，改动时不得绕过。

---

## 5. 外部依赖与引用

### 5.1 第三方库（按声明文件原文记录，本轮未联网核验版本可用性）

| 包 | 版本 | 声明位置 | 用途 |
|---|---|---|---|
| openpyxl | 3.1.5 | `requirements.txt` | Excel 双 Sheet 解析、模板、八表报告 |
| playwright | 1.60.0 | `requirements.txt` | 本地 Chrome PDF／截图、浏览器验收 |
| shapely | 2.1.2 | `warehouse_execution/requirements.txt` | 仓储执行内核几何判定 |
| react / react-dom | 19.3.1 | `package.json` | 界面 |
| three | 0.185.1 | `package.json` | 三维场景 |
| typescript | 7.0.2 | `package.json` (dev) | `tsc --noEmit` |
| vite | 8.2.0 | `package.json` (dev) | dev server、主构建、offline 构建 |
| @types/react / react-dom / three | 19.3.0 / 19.3.0 / 0.185.0 | `package.json` (dev) | 类型声明 |

HTTP 与 SQLite 接入使用 Python 标准库。安装依赖以 `requirements.txt`、`warehouse_execution/requirements.txt` 和 `package-lock.json` 为准。

> 待核实：`v2-native/` 内部若引用其它第三方库，需单独解析后再补声明；本文不声称「仅上述依赖」。

### 5.2 SDK 与外部服务

| 对象 | 说明 |
|---|---|
| DeepSeek API | `deepseek_agent.py:13-25`，默认 `https://api.deepseek.com`，调用 `/chat/completions` 与 `/models`，`Bearer` 鉴权。运行时默认模型 `deepseek-flash`、超时 60 s。**可选能力**，未配置时分析页不可用 |
| 远程求解器 | `v2-native/config.json:30-35` 列有 `http://localhost:8080/solve_loading_plan` 与 `fallback_to_local: true`。当前 `algorithm.mode = multi_start`，remote **未启用**；且运行 worker 禁止网络连接。属配置副本中的可选项，**不是展示路径的现行依赖** |
| 本地 Chrome / Chromium | UI06 原生 PDF 导出与 `tests/*browser*.py` 验收脚本需要 |

### 5.3 外部工程引用

- `engines/native/` 和 `engines/competition/` — 通用策略与比赛任务的本地引擎根。历史决策轨迹保存在 `runtime/private/legacy-competition-traces/`。
- 主工程 `启动LoadAgent.bat` — 被 `adapter.py:14` 读取以解析 `SOURCE=%~dp0…`。
- `LOADAGENT_SOURCE_ROOT` — 通用引擎路径的可选覆盖，日常运行使用本地默认值。
- 主工程 8521/8522 与科研管理台 8530 — 其它入口，**不属于本工作区**。

### 5.4 环境配置

| 变量 | 设置处 | 作用 |
|---|---|---|
| `LOADAGENT_SOURCE_ROOT` | `adapter.py:10`（读）、`dispatch_worker.py:29`（写） | 可选通用算法根覆盖 |
| `LOADAGENT_OUTPUT_ROOT` / `TEMP` / `TMP` / `MPLCONFIGDIR` | `adapter_worker.py:9`、`dispatch_worker.py:29` | 子进程写入 confinement |
| `PYTHONDONTWRITEBYTECODE` | `launch.py:19` | 不写 `__pycache__` |
| `DEEPSEEK_API_KEY` / `DEEPSEEK_BASE_URL` / `DEEPSEEK_MODEL` / `DEEPSEEK_TIMEOUT` | `deepseek_agent.py:14` | 环境变量**优先于** `runtime/private/deepseek.json` |

密钥文件为 `runtime/private/deepseek.json`（本地私有，`runtime/` 已被忽略）。**不要在文档、日志、证据或提交中写入密钥内容**。

### 5.5 端口与同源约束

- 8611 = Vite，`/api` 代理到 8612（`vite.config.ts:2`）。
- 8612 = 后端，默认绑定 `127.0.0.1`（`backend.py:415`），支持 `--port` / `--db` / `--ui-port`。
- POST 请求校验 `Origin`，只接受 8611 或空（`backend.py:361`）。
- `vite.config.ts:2` 的 `fs.deny` 显式屏蔽 `.env*`、`*.key/pem`、`.git`、`runtime/`、`acceptance/`、`reference/`、`exports/` 等目录。

---

## 6. 运行身份与证据

- ID 形态：数据集 `DS-<12位十六进制>`、草稿 `DRAFT-<12位十六进制>`、运行 `RUN-<16位十六进制>`、S1 计算 `CAL-<20位十六进制>`。
- 每次运行须记录：身份、日期、模式、输入版本、代码哈希、生成命令、必要随机种子、状态与失败说明。同日多版本不得覆盖。
- 冻结报告按日期与字节保留，**不改写**；需要导航时只加指针，不维护第二份活跃正文。
- 新非业务结果统一进 `artifacts/<topic>/<run-id>/`，业务数据库只进 `runtime/`。
- 证据目录的 run-id 目前存在四种形态（`RUN_YYYYMMDD_HHMMSS_<slug>`、`YYYYMMDD-HHMMSS`、纯日期、日期+slug）。新增统一按 `CONTRIBUTING.md` 的规则执行，历史目录不重命名。

---

## 7. 验证与测试

按变更范围选择验证，不把发布门禁无条件套到只读审计或纯文档修改。

| 范围 | 建议检查 |
|---|---|
| 纯文档 | 核对引用路径、命令、端口、依赖声明与代码一致 |
| Python 改动 | 对应聚焦用例，例如 `python -B -m pytest -q tests/test_dispatch_templates.py tests/test_dispatch_input_contract.py -o cache_dir=artifacts/cache/pytest`；早期 unittest 用例为 `python -B -m unittest discover -s tests -v` |
| 前端改动 | `npm run build`（含 `tsc --noEmit`）；`tests/*.test.mjs` 为 `node:test` 用例 |
| 浏览器验收 | 需在**允许启动 Playwright Chromium 的环境**执行 `tests/*browser*.py`；沙箱内 `spawn EPERM` 属环境限制，不得改写成通过 |
| 发布级 | 按交付范围核对集成、兼容、人工、网络与模型场景，记录测试筛选条件及覆盖情况 |

测试入口包括 pytest、unittest、Node 和 Playwright。`package.json` 定义前端构建入口。首次运行 pytest 时，在开发环境安装 `python -B -m pip install pytest`，再按改动选择测试。例如 `python -B -m pytest -q tests/test_competition_run.py tests/test_dispatch_entry.py -o cache_dir=artifacts/cache/pytest`。

---

## 8. 文档导航

59 份冻结 `.md` 已按 7 类复制到 [`docs/`](docs/INDEX.md)，原件已移入**工程外的可恢复隔离区**（非永久删除），根目录因此从 120 项降到 61 项。唯一可维护的归档导航是 [`docs/INDEX.md`](docs/INDEX.md)：分类索引、阅读顺序、23 条相对链接对照表，以及隔离区一键恢复方式都在那里。

开发规范见 [CONTRIBUTING.md](CONTRIBUTING.md)，[三维重构方案](docs/plans/3D_REFACTOR_PLAN.md) 位于 `docs/plans/`。方案中的实测截图仍从 `assets/3d-review/` 读取。

> 阶段编号消歧：`3D_REFACTOR_PLAN.md` 的 P0–P5 指三维视觉与建模阶段；`artifacts/structure-governance/` 的 P0-A/B/C/D 指文档治理阶段。两套编号同名不同义，不要混用。

> 已知限制：`docs/` 归档副本有 **21 条相对链接会断**；隔离区平铺原件有 **9/23 条有效**（文档之间的同级链接），另 14 条指向 `assets/ui02-p0-r2/` 的仍断。若要 23 条全部有效，用 `docs/INDEX.md` 第 7 节脚本把原件一键移回工作区根目录。冻结文档字节未改；历史哈希清单里的文档名是整理前根路径快照，不用于当前校验。永久清理隔离区需第三次授权。

下列按前缀索引仍可用于理解批次脉络：

| 前缀 | 内容 |
|---|---|
| `UI01_*` | 首页面：数据契约、隔离、浏览器验收、实施报告、变更记录 |
| `UI02_*` | 仓储场景与调度入口：事件契约、仓库模型、P0/P1 计划、决策登记、验收 |
| `UI03_*` | 事件体系：事件审计、数据血缘、导航契约、验收 |
| `UI04_*` | Agent 与风险规则：工具登记、审计、契约、验收 |
| `UI05_*` | 三维引擎：数据审计、Placement schema、验收 |
| `UI06_*` | 归档导出：数据库 schema、导出架构、验收 |
| `DISPATCH_ENTRY_*` | 双入口接口与持久化契约、审计、验收、变更、实施报告 |
| `DATASET_MANAGEMENT_*`、`RUN_MANAGEMENT_*` | 数据集与运行管理的契约、指南 |
| `WAREHOUSE_*`、`FORKLIFT_*`、`P0_*`、`PERFORMANCE_*` | 仓储布局、资源容量、时间模型、性能专题 |

另有 `delivery_manifest.json`（SHOWCASE-UI-01 冻结交付清单与代码哈希）、`.Codex/plans/`（历史实施计划）、`artifacts/agent-handoff/`（交接文档与核验快照）。阅读时先看对应 `*_CONTRACT.md`，再看 `*_IMPLEMENTATION_REPORT.md` 与 `*_BROWSER_ACCEPTANCE.md`。

---

## 9. 边界与免责

- 本项目为 **SIMULATION / 展示用途**，不是生产放行，也不构成企业现场验收结论。
- 文件来源按已登记SHA识别；装载单元v2的规格、作业节拍和费用单独标记为仿真假设，保留用户导入的实际来源标签。
- `S1` 的 2000 票／4000 件规模例外绑定单一文件 SHA（`adapter.py:8`），**属演示专用配置，不是通用能力**；重新生成输入需同步来源登记与专用规模配置。
- 文中「已核实」指本轮审计读到对应文件／字节／接口返回；配置副本中的可选项、模型名口径差异等未验证项见 [CONTRIBUTING.md 附录](CONTRIBUTING.md#附录已知偏差与待查项)。
- 本工作区使用独立的本地 Git 仓库；提交与发布按项目授权执行。

## 2026-11-13 局部修复

- Vite 依赖扫描入口限定为 `index.html`。文件监听排除 artifacts、acceptance、runtime、exports、v2-native 和 .Codex，启动与热更新聚焦前端资源。
- 单车装载、离线回放及新导出分别列出声明最大容积、车厢几何容积和有效容积。有效容积取声明值与几何值的较小值，容积利用率使用有效容积为分母。
- 仓储页按数据集与运行重置页面状态，档案筛选按数据集与运行保存。
- 只读兼容检查使用 `POST /api/dispatch/compatibility`，请求提供 `dataset_id`，或提供 `filename` 与工作簿 `base64`。响应版本为 `showcase-strategy-compatibility-v1`，包含输入哈希及三个策略的预检结果。正式运行仍执行草稿预检。


## 三类打包装载单元（loading-unit-plan-v2）

计划导入页点击“三类打包单元模板”，或下载 `/api/template?format=loading-unit-plan-v2&strategy=COST_V2`。四个工作表包含6种仿真规格和6票/12单元样例（内部78件）。一行一个不可拆分单元；相同订单号的单元整单同车。净重由用户填写，系统加皮重和包材计算毛重，规格宽×长×高转换为计算长×宽×高。

运行向导选择 COST_V2，勾选仿真规格和费用确认，应用“三类打包单元 · 六规格仿真”，预检后冻结运行。规格按版本核验，编辑后的工作簿无需逐文件SHA登记；实际文件来源和仿真假设分别保存。S1/COST_NATIVE继续读取旧契约，新单元契约使用COST_V2。

正立水平旋转、累计顶部载荷、层数及笼框对位在原生候选和后检执行。一名共享辅助员在设备清场后10秒/单元复核，再60秒/车固定；离场检查20秒。人工60元/小时，仅计复核和固定，按车向上取整到分，纳入责任费用。样例3辆一次性车辆，逐车900元；参数均为已声明仿真假设。

仓储、单车和离线回放按同一单元及规格构建模型。页面和XLSX/CSV分别显示票、单元、内部件、净毛重、包络体积；装载率使用单元外包络。完整契约与本批验收见 [装载单元说明](docs/contracts/LOADING_UNITS_V2.md)。

本地工作区整理、归档位置及恢复方式见 [归档索引](docs/workspace-archive.md)。
