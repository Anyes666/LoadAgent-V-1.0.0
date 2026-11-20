# 开发规范（showcase-workbench）

> 适用对象：本工作区的源码、配置、文档、测试与证据。2026-11-12 制定。
> 本文与代码冲突时以代码为准；本文与平台规则或当次任务要求冲突时，**以平台规则和当次任务要求为准**。

---

## A. 适用范围与优先级

1. 平台规则与工具权限。
2. 本次明确的任务要求（决定工作范围，做完必要验证即停止）。
3. 本工作区根 `AGENTS.md` 内的治理与权限边界。
4. 本规范。
5. [README.md](README.md) 的工程说明。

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
| 新非业务结果 | `artifacts/<topic>/<run-id>/` | 写回源码目录、测试源码或冻结研究目录 |
| 验收批次 | `acceptance/<主题>_<YYYYMMDD_HHMMSS>/` | 追加到已冻结的历史批次 |
| 构建产物 | `dist/`、`assets/offline/`（由对应源码构建） | 手改 bundle 掩盖缺失源码 |
| 导出报告 | `exports/ui06/` | 把导出目录当源码 |
| 缓存 | `artifacts/cache/pytest`、`artifacts/cache/ruff` | 散落到根目录 |

- 比赛任务与 COST_V2 使用 `workbench/competition/`、`workbench/cost_v2/`。其余根模块按职责分批搬迁，每批核对入口、离线导出、测试及子进程。
- 59 份冻结 `.md` 已按 7 类**复制**到 `docs/`（原名、原字节），根目录原件已移入**工程外可恢复隔离区**（`showcase-workbench-quarantine/20261113-013239/`，非永久删除，可一键移回）。唯一活跃导航为 [`docs/INDEX.md`](docs/INDEX.md)。冻结文档按字节保留，不改写、不维护第二份活跃正文；**永久清理隔离区需第三次授权**。
- `docs/acceptance/` 是验收文档，根 `acceptance/` 是验收批次证据目录，两者不可混用；冻结文档正文里的相对路径一律以工作区根为基准。
- 根目录保留启动、配置、主要文档及既有的平铺模块。新增后端实现放进所属包，执行计划进 `.Codex/plans/`，长期方案进 `docs/plans/`，证据进 `artifacts/<topic>/<batch>/`。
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
| 证据目录 | `artifacts/<topic>/<run-id>/`；**新增统一 `RUN_YYYYMMDD_HHMMSS_<slug>`** | `RUN_20261112_230859_readme-audit` |
| 验收批次 | `acceptance/<主题>_<YYYYMMDD_HHMMSS>` | `DATASET_MANAGEMENT_20261106_110055` |
| 运行 / 数据集 / 草稿 / 计算 | `RUN-`、`DS-`、`DRAFT-`、`CAL-` + 十六进制 | `RUN-de42d202a1d5` |
| 策略 ID | 固定三种，大写 | `S1`、`COST_NATIVE`、`COST_V2` |
| API 路径 | `/api/` + 小写中划线，REST 子资源用斜杠 | `/api/run-drafts/{id}/preflight` |

同日多版本不得覆盖，用不同 run-id 或日期时间后缀区分。

---

## E. 提交规范

开发远端为 `Anyes666/LoadAgent-V-1.0.0`，基线在 `main`。按 [AGENTS.md](AGENTS.md) 的授权边界暂存、提交和推送。实验源码身份见 [实验记录指南](artifacts/README.md)。

- 提交信息用 Conventional Commits：`<type>(<scope>): <简述>`，`type` 取 `feat` / `fix` / `docs` / `refactor` / `test` / `chore` / `perf`，`scope` 用模块前缀或页面名。
- 一次提交一个逻辑变更。文档同步与代码改动分开；不把目录整理、CI 修复夹带业务规则变更。
- 提交前检查：聚焦测试通过、前端 `npm run build`（若改前端）、依赖声明与锁文件同步、无密钥与大文件、diff 中无意外删除。
- Git 管理源码、可公开文档、锁文件及经审核的夹具。`artifacts/README.md` 随源码维护，运行批次、验收产物、私有映射和本地计划留在本地。暂存前逐项检查，不依赖忽略规则判断数据是否可以分发。
- 依赖变更必须同步声明文件与锁文件；前端产物由对应源码构建，不手改 bundle。

---

## F. 变更审批

**重大改动必须先取得明确审批，再实施**（沿用主工程 `AGENTS.md` 边界）：替换或另建工作台、切换前端技术栈、重构整体架构或模块边界、迁移源码根／日常入口／端口／业务库、重排主要页面导航、改变整单／安全／经济核心业务规则、变更数据或归档含义、替换默认调度策略、引入 RL 或大规模策略实验、重大依赖升级、目录批量搬迁。

- 审批前可做只读核验并提交具体方案：原因、涉及文件与界面、行为与数据影响、验证方式、回退方式。
- 已获批范围不得实质扩大；范围变大要重新审批。
- 局部 Bug 修复、受控验证、纯文档更新可继续执行，但**不得夹带**上述重大改动。
- 本规范不授权：暂存 / 提交 / 推送 / 发布 / 部署 / 日常服务重启 / 数据迁移 / 触碰指定备份目录。
- 保持 SIMULATION / PARTIAL；文档更新不等于生产放行。

---

## G. 证据与身份

新运行／实验／验收记录须包含：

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
| 发布 / 交付 / 完整门禁 | 另行覆盖 integration、legacy、manual、network、llm 被默认排除的 marker |
| 浏览器导出 | 必须在允许启动 Playwright Chromium 的环境执行；沙箱 `spawn EPERM` 属环境限制，**不得改写成通过** |

- 没有新代码改动、失败或未解决风险时，不重复运行已通过的同一检查。
- 不改 marker、ignore 或验收阈值来制造通过。
- 交付报告须写明：修改文件、命令与结果、失败 / skip / xfail、警告、未跑项、剩余风险。

---

## 附录：已知偏差与待查项

以下为 2026-11-12 只读审计发现，**只作登记，不在本次文档编写中扩大为改造**。标注「待查」的项未经运行验证，不得当作事实引用。下表中的冻结文档名均可在 [`docs/INDEX.md`](docs/INDEX.md) 查到归档位置；归档副本字节与整理前一致，行号不变。P0 全量引用审计结果见 [`P0-A-引用审计报告.md`](artifacts/structure-governance/P0-20261112-233748/P0-A-引用审计报告.md)。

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

## 附：本次文档落地说明

- 新增：`README.md`、`CONTRIBUTING.md`。
- 局部修复：`backend.py:342` 文案、`.gitignore`、`启动独立展示工作台.bat` 行尾。
- 未做：git 初始化 / 暂存 / 提交 / 推送；目录重构；冻结文档改写；服务重启；测试与构建执行。
- 依据：[`artifacts/readme-governance-audit/20261112-230859/审计与README改造方案.md`](artifacts/readme-governance-audit/20261112-230859/审计与README改造方案.md)。
