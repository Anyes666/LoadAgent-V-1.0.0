# 开发规范（showcase-workbench）

> 适用于本工作区的源码、配置、文档、测试与证据。实际行为依据源码和可核验结果，开发规则和授权边界见 [AGENTS.md](AGENTS.md)。

---

## A. 适用范围与优先级

1. 平台规则与工具权限。
2. 本次明确的任务要求（决定工作范围，做完必要验证即停止）。
3. 适用的上层 `AGENTS.md`。
4. 本工作区根 `AGENTS.md` 内的治理与权限边界。
5. 本规范。
6. [README.md](README.md) 的工程说明。

**实际执行结果、代码推断、未核实事项必须分别表述。** 只有取得实际证据的检查才能写成「已验证」。

---

## B. 代码风格

### Python

- 现状：紧凑风格、无全仓类型标注、无 formatter / linter 配置。新增代码**遵循所在文件的现有风格**，不引入全仓重排，不擅自添加 Black / ruff 之类会造成大面积 diff 的工具。
- 编码统一 UTF-8（无 BOM）；写 JSON 用 `ensure_ascii=False`；时间字段用带 `+08:00` 的 ISO 字符串。
- 模块级常量用大写下划线；函数、变量用 `snake_case`；私有辅助以下划线开头。
- 显式抛出 `ValueError` / `PermissionError` 等具体异常，错误信息用中文且带可定位的字段或路径；不要裸 `except: pass`。
- 所有 Python 命令带 `-B`（或设 `PYTHONDONTWRITEBYTECODE=1`），编译检查用独立 `PYTHONPYCACHEPREFIX`，不把 `__pycache__` 写进源码树。
- 子进程入口一律用 `sys.executable -B`，标准输入输出显式 `reconfigure(encoding='utf-8')`。

### TypeScript / React

- 沿用 `tsconfig.json`：`strict: true`、`jsx: react-jsx`、`moduleResolution: Bundler`、`noEmit: true`。
- 组件文件 `PascalCase.tsx`，工具与类型模块 `camelCase.ts`；样式按模块拆 `xxx.css`，不写全局内联样式堆。
- 页面用 `React.lazy` 分包（现有六页如此）；路由只走 `navigation.ts` 的 `readRoute` / `navigate`，不自行拼 hash。
- 前端调用后端统一经 `/api/` 相对路径（Vite 代理），不硬编码 `http://127.0.0.1:8612`。

### Windows 批处理

- **`.bat` 必须保持 CRLF 行尾 + 无 BOM**。用会写裸 LF 的编辑器改完，必须用字节级方式重写并验证，否则 `cmd` 可能错误解析（尤其 `for` 循环）。
- 修改后做字节校验：CRLF 数等于逻辑行数、裸 LF 为 0、无 BOM、正文未变。**不要为了校验而直接执行会拉起服务的启动脚本**。

### 文档

- 简体中文，短句优先，表格优先。冻结报告保留日期与字节，不改写。
- 引用具体行为时给出文件路径与行号；引用命令时与 `package.json` / 脚本实际参数一致。

---

## C. 目录约定

| 类别 | 只能放这里 | 禁止 |
|---|---|---|
| 产品源码 | 前端 `src/`，后端按职责进入 `workbench/`，薄入口保留在工作区根 | 写进 `artifacts/`、`acceptance/`、`runtime/`、`dist/` |
| 前端源码 | `src/` | 在 `dist/` 或 `assets/offline/` 手改构建产物 |
| 本地算法 | `engines/native/`、`engines/competition/`、`v2-native/` | 将不同策略身份的快照直接混用 |
| 独立子系统 | 自建包目录，**自带 README + `requirements.txt`**（参照 `warehouse_execution/`） | 悄悄把新依赖塞进另一个包 |
| 运行数据 | `runtime/`；每次运行独立子目录 `runtime/adapter/<id>/`、`runtime/dispatch/<id>/` | 活跃数据库按普通文件搬迁、跨 Run 复用目录 |
| 静态契约 | `reference/` | 把企业原始数据、可识别数据放进来 |
| 可复用实验脚本 | 实际新增时放 `experiments/<主题>/` | 将本地运行输出混入脚本目录 |
| 执行计划 | `.Codex/plans/` | 混入长期技术文档 |
| 长期技术方案 | `docs/plans/` | 混入本地执行记录 |
| 获批版本的系统架构与算法说明 | 根目录 [系统架构与算法说明.md](系统架构与算法说明.md) | 将未获批的候选方案写成现行行为 |
| 实验批次 | `artifacts/<主题>/RUN_YYYYMMDD_HHMMSS_<简名>/` | 写回源码目录、测试源码或冻结研究目录 |
| 验收批次 | `acceptance/<主题>_<YYYYMMDD_HHMMSS>/` | 追加到已冻结的历史批次 |
| 构建产物 | `dist/`、`assets/offline/`（由对应源码构建） | 手改 bundle 掩盖缺失源码 |
| 导出报告 | `exports/ui06/` | 把导出目录当源码 |
| 缓存 | `artifacts/cache/pytest`、`artifacts/cache/ruff` | 散落到根目录 |

- 比赛任务与 COST_V2 使用 `workbench/competition/`、`workbench/cost_v2/`。其余根模块按职责分批搬迁，每批核对入口、离线导出、测试及子进程。
- 59 份冻结 `.md` 已按 7 类复制到 `docs/`，保留原名与原字节。此前的根目录原件已移入工程外可恢复隔离区 `showcase-workbench-quarantine/20261113-013239/`，删除原件须经用户明确授权。使用 [`docs/INDEX.md`](docs/INDEX.md) 查找冻结文档。
- `docs/acceptance/` 是验收文档，根 `acceptance/` 是验收批次证据目录，两者不可混用；冻结文档正文里的相对路径一律以工作区根为基准。
- 根目录保留启动、配置、主要文档及既有的平铺模块。新增后端实现放进所属包。
- `assets/3d-review/` 保存三维实测截图，通过 `docs/plans/3D_REFACTOR_PLAN.md` 的相对路径引用。后续整理时，应同批核验截图及文档引用。
- 不使用个人机器绝对路径作为必需输入输出；已有资源解析走 `adapter.source_root()` 与 `LOADAGENT_SOURCE_ROOT`。

---

## D. 命名规则

| 对象 | 规则 | 示例 |
|---|---|---|
| Python 模块 / 函数 | `snake_case` | `dispatch_progress.py`、`solver_observer()` |
| Python 常量 | 大写下划线 | `S1_LARGE_DEMO_SHA`、`POLICIES` |
| React 组件 | `PascalCase.tsx` | `WarehousePage.tsx`、`DispatchWizard.tsx` |
| TS 工具 / 类型 | `camelCase.ts` | `runManagement.ts`、`loadingTypes.ts` |
| 样式 | 与模块同名小写 `.css` | `warehouse.css` |
| 契约文档 | `<主题>_CONTRACT.md` | `DISPATCH_ENTRY_CONTRACT.md` |
| 指南 / 验收 / 变更 | `<主题>_GUIDE.md` / `*_BROWSER_ACCEPTANCE.md` / `*_CHANGELOG.md` | `DATASET_MANAGEMENT_GUIDE.md` |
| 冻结实施报告 | `<批次>_IMPLEMENTATION_REPORT.md` | `UI06_IMPLEMENTATION_REPORT.md` |
| 实验目录 | `artifacts/<主题>/RUN_YYYYMMDD_HHMMSS_<简名>/` | `RUN_20261112_230859_readme-audit` |
| 验收批次 | `acceptance/<主题>_<YYYYMMDD_HHMMSS>` | `DATASET_MANAGEMENT_20261106_110055` |
| 运行 / 数据集 / 草稿 / 计算 | `RUN-`、`DS-`、`DRAFT-`、`CAL-` + 十六进制 | `RUN-de42d202a1d5` |
| 策略 ID | 记录入口实际生效的策略标识 | 比赛 `S1_BATCH_V2`，通用 `S1`、`COST_NATIVE`、`COST_V2` |
| API 路径 | `/api/` + 小写中划线，REST 子资源用斜杠 | `/api/run-drafts/{id}/preflight` |

同日多版本不得覆盖，用不同 run-id 或日期时间后缀区分。

---

## E. 提交规范

工作区已使用 Git，本地 `main` 跟踪 `origin/main`，GitHub 的 `Anyes666/LoadAgent-V-1.0.0` 是开发远端。开工前可用 `git status --short --branch` 和 `git remote -v` 核对本地分支状态与远端配置。按 [AGENTS.md](AGENTS.md) 的授权边界暂存、提交和推送。实验源码身份见 [实验记录指南](artifacts/README.md)。

- 提交信息用 Conventional Commits：`<type>(<scope>): <简述>`，`type` 取 `feat` / `fix` / `docs` / `refactor` / `test` / `chore` / `perf`，`scope` 用模块前缀或页面名。
- 一次提交一个逻辑变更。文档同步与代码改动分开；不把目录整理、CI 修复夹带业务规则变更。
- 提交前检查：聚焦测试通过、前端 `npm run build`（若改前端）、依赖声明与锁文件同步、无密钥与大文件、diff 中无意外删除。
- Git 管理源码、可公开文档、锁文件及经审核的夹具。`artifacts/README.md` 随源码维护，运行批次、验收产物、私有映射和本地计划留在本地。暂存前逐项检查，不依赖忽略规则判断数据是否可以分发。
- 依赖变更必须同步声明文件与锁文件；前端产物由对应源码构建，不手改 bundle。

---

## F. 变更审批

以下改动须先按 [AGENTS.md](AGENTS.md#数据保护与授权) 取得用户明确批准。范围包括替换或另建工作台、切换前端技术栈、重构整体架构或模块边界、迁移源码根／日常入口／端口／业务库、重排主要页面导航、修改业务规则（如整票同车、安全或经济放行）、变更数据或归档含义、替换默认调度策略、引入 RL 或大规模策略实验、重大依赖升级、目录批量搬迁。

- 审批前可做只读核验并提交具体方案：原因、涉及文件与界面、行为与数据影响、验证方式、回退方式。
- 已获批范围不得实质扩大；范围变大要重新审批。
- 局部 Bug 修复、受控验证、纯文档更新可继续执行，但**不得夹带**上述重大改动。
- 暂存、提交、推送、发布、部署、日常服务重启、业务库迁移、操作指定备份目录和删除原件均按用户明确授权执行。
- 保持 SIMULATION / PARTIAL；文档更新不等于生产放行。

### 稳定版本审批与留档

1. 每版优化达到适用验收标准后，向用户提交该版本的改动范围、验证结果、覆盖缺口、证据位置和回退方式，请用户明确审批。
2. 用户批准后，更新 [系统架构与算法说明](系统架构与算法说明.md) 的基线和受影响章节。核对实际入口、功能与模块、数据契约、策略、业务规则、求解参数和验证来源。对于没有改变系统行为的版本，只需更新基线及该版证据。
3. 为获批版本新建 `acceptance/稳定版本_<YYYYMMDD_HHMMSS>/版本记录.md`，记录批准时间及范围、版本标识、改动、验证结果、证据位置和回退方式，并关联系统说明的变更章节及适用的 `manifest.json`。版本标识记录提交 SHA 与工作区状态。有未提交改动或无提交时，关联可核对的源码快照或补丁及哈希。
4. 核对版本记录、系统说明和验证证据对应同一实际版本。历史记录按原版本保留，遵守 [数据保护与授权](AGENTS.md#数据保护与授权)。涉及提交、推送、部署等操作时，按批准中明确涵盖的范围执行。

---

## G. 证据与身份

新实验按 [实验记录指南](artifacts/README.md) 保存 `manifest.json`。运行与验收记录按其范围引用对应证据，保留以下身份信息：

1. 身份（`strategy_id`、`strategy_version`、run-id）；
2. 日期与模式（SIMULATION / 演示 / 验收）；
3. 输入版本（文件 sha256、数据集 ID、版本）；
4. 代码版本（提交 SHA、工作区状态和必要的源码快照或哈希，无提交写 `null`）；
5. 生成命令、必要随机种子；
6. 状态、耗时、失败说明与保留的失败现场。

- 受保护资产移动必须先复制 + 哈希校验，删除原件另行授权；不把新整理操作追加到已冻结批次。
- 冻结报告按日期与字节保留，不改写；需要新版本就新建目录。
- 演示输入若重新生成，文件 SHA 会变，**必须同步** `reference/dataset_sources.json` 的来源登记与 `adapter.py` / `adapter_worker.py` 中的专用规模配置。
- 对照实验须分离「搜索质量对照」与「业务增益对照」，不同目标函数的结果不可相减、不可互相冠名。

---

## H. 安全边界

- **worker 写入 confinement**：`adapter_worker.py`、`dispatch_worker.py` 的 `sys.addaudithook` 不得绕过；越界写、子进程、网络连接一律拒绝。
- **LLM 只解释，不改写结果**：`deepseek_agent.py` 无业务写入；生产计算、规则后检、审计与导出事实由确定性代码决定。
- 密钥只存 `runtime/private/deepseek.json` 或环境变量；不写进文档、日志、证据、导出、提交。
- POST 的 `Origin` 校验与 `vite.config.ts` 的 `fs.deny` 不得放宽；24 MiB 请求上限属输入保护。
- 导入、删除、恢复、导出等操作先核对数据集与 Run 的活跃状态；破坏性验证只用临时库或验收夹具库。
- 原始企业数据、可识别衍生数据、运行数据库、密钥、私有归档不直接交付。

---

## I. 验证清单（按变更范围选，不搞一刀切）

| 变更 | 必做 |
|---|---|
| 纯文档 / 只读审计 | 核对引用、路径、命令、端口、依赖声明与代码一致；不默认跑产品全套测试 |
| Python 局部改动 | 覆盖真实改动路径的聚焦 pytest / unittest；`ast.parse` 或 `compileall`（独立 pycache 根） |
| 前端改动 | `npm run build`（含 `tsc --noEmit`） |
| 模块边界 / 入口改动 | 同时验证真实入口、旧兼容入口、`python -m` 动态入口、前端构建产物 |
| 发布 / 交付 / 完整门禁 | 按交付范围核对集成、兼容、人工、网络和模型场景，记录筛选条件及覆盖情况 |
| 浏览器导出 | 必须在允许启动 Playwright Chromium 的环境执行；沙箱 `spawn EPERM` 属环境限制，**不得改写成通过** |

- 没有新代码改动、失败或未解决风险时，不重复运行已通过的同一检查。
- 不改 marker、ignore 或验收阈值来制造通过。
- 交付报告须写明：修改文件、命令与结果、失败 / skip / xfail、警告、未跑项、剩余风险。

---

## 附录：已知偏差与待查项

以下为 2026-11-12 只读审计发现，**只作登记，不在本次文档编写中扩大为改造**。标注「待查」的项未经运行验证，不得当作事实引用。下表中的冻结文档名均可在 [`docs/INDEX.md`](docs/INDEX.md) 查到归档位置；归档副本字节与整理前一致，行号不变。P0 全量引用审计结果见 本机历史档案 `artifacts/structure-governance/P0-20261112-233748/P0-A-引用审计报告.md`。

| # | 项 | 证据 | 状态 |
|---|---|---|---|
| 1 | `DISPATCH_ENTRY_CONTRACT.md:5` 只列 S1 / COST_NATIVE，代码已有 COST_V2 | `dispatch_config.py:47` | 已核实，冻结文档不改写 |
| 2 | `UI01_IMPLEMENTATION_REPORT.md:10` 仍写「其他五页主体为空」 | 首轮实施报告 | 已核实，冻结文档不改写 |
| 3 | 模板策略错误文案曾漏 COST_V2 | `backend.py:341-342` | **本次已修正文案**（重启后生效） |
| 4 | `src/` 双身份易误读 | `adapter_worker.py:6,42-43` | 已在 README 4.3 说明 |
| 5 | 双源码根、策略身份用 sha256 | `dispatch_config.py:24-43` | 已在 README 4.4 说明 |
| 6 | 本地 Git 与开发远端 | 本文 E 节 | 以实际分支和远端为准 |
| 7 | `.gitignore` 曾未忽略 `artifacts/`（42,776 文件）与 `acceptance/`（981 文件 / 约 1.5 GB）、`assets/offline/` | `.gitignore` | **本次已补齐** |
| 8 | 测试五类入口并存（unittest / pytest / `node:test` / `node --loader ./tests/ts_resolver.mjs --test` / Playwright 脚本）、`package.json` 无 `test` script、无 pytest.ini / CI | `tests/` 扫描 | 已登记，未统一 |
| 9 | 单一 SHA 专用规模例外（2000 票 / 4000 件、900 s）与 `os.replace` 40 次重试属演示技术债 | `adapter.py:8,49-51,120`；`adapter_worker.py:45-62` | 已在 README 第 9 节标注，**不得写成通用能力** |
| 10 | 启动 BAT 曾为裸 LF、无 BOM | 字节实测 | **本次已改为 CRLF + 无 BOM**；未执行启动验证，不判定历史是否故障 |
| 11 | `v2-native/config.json:64` 模型 `deepseek-v4-flash` 与 `deepseek_agent.py:14` 运行时默认 `deepseek-flash` 不同源；config 的 remote solver 与 worker 禁网络冲突 | 两处文件 | **展示路径实际生效者待查**，勿写成现行配置 |
| 12 | `v2-native/` 无独立依赖声明，内部第三方引用未逐一解析 | 文件清单 | 待查 |
| 13 | `delivery_manifest.json` 的 `code_hashes` 是 2026-11-04 SHOWCASE-UI-01 冻结快照（含 `backend.py`、启动 BAT），与当前工作区已不一致；**不得拿它校验当前源码身份** | `delivery_manifest.json:8-30` | 已核实，冻结清单不改写 |

---

## 附：2026-11-12 文档落地记录

- 新增：`README.md`、`CONTRIBUTING.md`。
- 局部修复：`backend.py:342` 文案、`.gitignore`、`启动独立展示工作台.bat` 行尾。
- 当时仅实施上述文档与局部修复。当前 Git 配置以 E 节为准。
- 依据：本机历史档案 `artifacts/readme-governance-audit/20261112-230859/审计与README改造方案.md`。
