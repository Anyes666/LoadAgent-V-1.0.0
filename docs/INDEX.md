# 文档档案索引

> 本文件索引 59 份冻结历史文档。现行方案及工作区归档索引单独维护。
> 工程说明见根目录 [`README.md`](../README.md)，开发规范见 [`CONTRIBUTING.md`](../CONTRIBUTING.md)。
> 整理批次：`artifacts/structure-governance/P0-20261112-233748/`。

## 1. 这份索引解决什么

2026-11-12 的 P0 文档治理把根目录 59 份冻结报告复制到 `docs/` 下 7 类目录；2026-11-13 的 P0-D 把**原件移入工程外的可恢复隔离区**（不是永久删除）。根目录因此从 120 项降到 61 项，`.md` 只剩 3 份活跃文档。
当前存在**三份字节完全相同的副本**：隔离区原件本体（平铺）、`docs/` 七类归档副本、独立备份。

- 分类检索走本索引进 `docs/` 副本；其内部 21 条相对链接会断，用第 5 节对照表跳转。
- 隔离区平铺使**文档之间的同级链接有效（9/23 条）**，但 14 条指向 `assets/ui02-p0-r2/` 的根相对链接仍断；若要 23 条全部有效，用第 7 节脚本把原件一键移回工作区根目录。
- 隔离区与恢复方式见第 7 节；永久清理需第三次授权。
- 根目录白名单与新增文件落点规则见 [`CONTRIBUTING.md`](../CONTRIBUTING.md) C 节。
- 活跃文档见 [三维重构方案](plans/3D_REFACTOR_PLAN.md) 和 [工作区归档索引](workspace-archive.md)。

## 2. 命名消歧

| 路径 | 内容 |
|---|---|
| `docs/acceptance/` | **验收文档**（9 份 Markdown：浏览器验收记录、验收标准） |
| `acceptance/`（工作区根） | **验收批次证据目录**（981 个文件／约 1.5 GB：数据库、截图、结果 JSON），已被 `.gitignore` 忽略 |

两者名字相近但性质不同，不要互相写入。

## 3. 阅读与路径基准

- 冻结文档正文里出现的 `artifacts/`、`acceptance/`、`tests/`、`runtime/`、`assets/` 等相对路径，**一律以工作区根为基准**，不是以 `docs/<类>/` 为基准。
- 阅读顺序建议：先看 `contracts/` 中的 `*_CONTRACT.md`，再看 `reports/` 的实施报告，最后看 `acceptance/` 的验收记录。
- `UI01_`–`UI06_` 是迭代批次编号，同一主题的契约可能跨批次；按下面的分类查更快。

## 4. 分类索引（59 份）

### 4.1 `contracts/` — 契约、schema、数据与事件审计（20 份）

- [DATASET_MANAGEMENT_CONTRACT.md](contracts/DATASET_MANAGEMENT_CONTRACT.md)
- [DISPATCH_ENTRY_CONTRACT.md](contracts/DISPATCH_ENTRY_CONTRACT.md)
- [RUN_MANAGEMENT_CONTRACT.md](contracts/RUN_MANAGEMENT_CONTRACT.md)
- [UI01_DATA_CONTRACT.md](contracts/UI01_DATA_CONTRACT.md)
- [UI01_DATA_ISOLATION.md](contracts/UI01_DATA_ISOLATION.md)
- [UI02_ADAPTER_AUDIT.md](contracts/UI02_ADAPTER_AUDIT.md)
- [UI02_EVENT_CONTRACT.md](contracts/UI02_EVENT_CONTRACT.md)
- [UI02_WAREHOUSE_MODEL.md](contracts/UI02_WAREHOUSE_MODEL.md)
- [UI03_DATA_PROVENANCE.md](contracts/UI03_DATA_PROVENANCE.md)
- [UI03_EVENT_AUDIT.md](contracts/UI03_EVENT_AUDIT.md)
- [UI03_EVENT_CONTRACT.md](contracts/UI03_EVENT_CONTRACT.md)
- [UI03_NAVIGATION_CONTRACT.md](contracts/UI03_NAVIGATION_CONTRACT.md)
- [UI04_AGENT_AUDIT.md](contracts/UI04_AGENT_AUDIT.md)
- [UI04_DATA_CONTRACT.md](contracts/UI04_DATA_CONTRACT.md)
- [UI04_RISK_RULE_AUDIT.md](contracts/UI04_RISK_RULE_AUDIT.md)
- [UI05_3D_ENGINE_AUDIT.md](contracts/UI05_3D_ENGINE_AUDIT.md)
- [UI05_DATA_AUDIT.md](contracts/UI05_DATA_AUDIT.md)
- [UI05_PLACEMENT_SCHEMA.md](contracts/UI05_PLACEMENT_SCHEMA.md)
- [UI06_DATABASE_SCHEMA.md](contracts/UI06_DATABASE_SCHEMA.md)
- [UI06_DATA_AUDIT.md](contracts/UI06_DATA_AUDIT.md)

### 4.2 `acceptance/` — 浏览器验收与验收标准（9 份）

- [DISPATCH_ENTRY_BROWSER_ACCEPTANCE.md](acceptance/DISPATCH_ENTRY_BROWSER_ACCEPTANCE.md)
- [P0_PERFORMANCE_ACCEPTANCE_FINAL.md](acceptance/P0_PERFORMANCE_ACCEPTANCE_FINAL.md)
- [UI01_BROWSER_ACCEPTANCE.md](acceptance/UI01_BROWSER_ACCEPTANCE.md)
- [UI02_BROWSER_ACCEPTANCE.md](acceptance/UI02_BROWSER_ACCEPTANCE.md)
- [UI02_EXPANSION_ACCEPTANCE_CRITERIA.md](acceptance/UI02_EXPANSION_ACCEPTANCE_CRITERIA.md)
- [UI03_BROWSER_ACCEPTANCE.md](acceptance/UI03_BROWSER_ACCEPTANCE.md)
- [UI04_BROWSER_ACCEPTANCE.md](acceptance/UI04_BROWSER_ACCEPTANCE.md)
- [UI05_BROWSER_ACCEPTANCE.md](acceptance/UI05_BROWSER_ACCEPTANCE.md)
- [UI06_BROWSER_ACCEPTANCE.md](acceptance/UI06_BROWSER_ACCEPTANCE.md)

### 4.3 `reports/` — 实施报告与实施计划（14 份）

- [DISPATCH_ENTRY_AUDIT.md](reports/DISPATCH_ENTRY_AUDIT.md)
- [DISPATCH_ENTRY_IMPLEMENTATION_REPORT.md](reports/DISPATCH_ENTRY_IMPLEMENTATION_REPORT.md)
- [UI01_IMPLEMENTATION_REPORT.md](reports/UI01_IMPLEMENTATION_REPORT.md)
- [UI02_IMPLEMENTATION_PLAN.md](reports/UI02_IMPLEMENTATION_PLAN.md)
- [UI02_IMPLEMENTATION_REPORT.md](reports/UI02_IMPLEMENTATION_REPORT.md)
- [UI02_P1_IMPLEMENTATION_PLAN.md](reports/UI02_P1_IMPLEMENTATION_PLAN.md)
- [UI03_IMPLEMENTATION_PLAN.md](reports/UI03_IMPLEMENTATION_PLAN.md)
- [UI03_IMPLEMENTATION_REPORT.md](reports/UI03_IMPLEMENTATION_REPORT.md)
- [UI04_IMPLEMENTATION_PLAN.md](reports/UI04_IMPLEMENTATION_PLAN.md)
- [UI04_IMPLEMENTATION_REPORT.md](reports/UI04_IMPLEMENTATION_REPORT.md)
- [UI05_IMPLEMENTATION_PLAN.md](reports/UI05_IMPLEMENTATION_PLAN.md)
- [UI05_IMPLEMENTATION_REPORT.md](reports/UI05_IMPLEMENTATION_REPORT.md)
- [UI06_IMPLEMENTATION_PLAN.md](reports/UI06_IMPLEMENTATION_PLAN.md)
- [UI06_IMPLEMENTATION_REPORT.md](reports/UI06_IMPLEMENTATION_REPORT.md)

### 4.4 `plans/` — 计划、决策登记、工具登记（4 份）

- [PERFORMANCE_PLAN.md](plans/PERFORMANCE_PLAN.md)
- [UI02_P0_R2_DECISION_REGISTER.md](plans/UI02_P0_R2_DECISION_REGISTER.md)
- [UI04_AGENT_TOOL_REGISTRY.md](plans/UI04_AGENT_TOOL_REGISTRY.md)
- [UI06_EXPORT_ARCHITECTURE.md](plans/UI06_EXPORT_ARCHITECTURE.md)

### 4.5 `guides/` — 使用指南（2 份）

- [DATASET_MANAGEMENT_GUIDE.md](guides/DATASET_MANAGEMENT_GUIDE.md)
- [RUN_MANAGEMENT_GUIDE.md](guides/RUN_MANAGEMENT_GUIDE.md)

### 4.6 `changelog/` — 变更记录（6 份）

- [DISPATCH_ENTRY_CHANGELOG.md](changelog/DISPATCH_ENTRY_CHANGELOG.md)
- [UI01_CHANGELOG.md](changelog/UI01_CHANGELOG.md)
- [UI03_CHANGELOG.md](changelog/UI03_CHANGELOG.md)
- [UI04_CHANGELOG.md](changelog/UI04_CHANGELOG.md)
- [UI05_CHANGELOG.md](changelog/UI05_CHANGELOG.md)
- [UI06_CHANGELOG.md](changelog/UI06_CHANGELOG.md)

### 4.7 `research/` — 仓储与性能专题（4 份）

- [FORKLIFT_REPLAY_TIME_MODEL_FINAL.md](research/FORKLIFT_REPLAY_TIME_MODEL_FINAL.md)
- [WAREHOUSE_COORDINATE_FINAL_SPEC.md](research/WAREHOUSE_COORDINATE_FINAL_SPEC.md)
- [WAREHOUSE_LAYOUT_FINAL_DESIGN.md](research/WAREHOUSE_LAYOUT_FINAL_DESIGN.md)
- [WAREHOUSE_RESOURCE_CAPACITY_ANALYSIS.md](research/WAREHOUSE_RESOURCE_CAPACITY_ANALYSIS.md)

## 5. 冻结文档内部相对链接对照表

共 **23 条**。按 7 类归档且不修改冻结字节的前提下，**2 条仍有效、21 条会断**。
下表第四列是**从本索引出发**的可用跳转，点击即可到达目标；冻结文档正文未被改动。

| 源文档（归档位置） | 原链接 | 状态 | 从本索引跳转 |
|---|---|---|---|
| [FORKLIFT_REPLAY_TIME_MODEL_FINAL.md](research/FORKLIFT_REPLAY_TIME_MODEL_FINAL.md):11 | `assets/ui02-p0-r2/05_forklift_time_model.svg` | 断链 · 根相对资源 | [assets/ui02-p0-r2/05_forklift_time_model.svg](../assets/ui02-p0-r2/05_forklift_time_model.svg) |
| [PERFORMANCE_PLAN.md](plans/PERFORMANCE_PLAN.md):10 | `P0_PERFORMANCE_ACCEPTANCE_FINAL.md` | 断链 · 跨类 | [P0_PERFORMANCE_ACCEPTANCE_FINAL.md](acceptance/P0_PERFORMANCE_ACCEPTANCE_FINAL.md) |
| [UI02_EXPANSION_ACCEPTANCE_CRITERIA.md](acceptance/UI02_EXPANSION_ACCEPTANCE_CRITERIA.md):44 | `P0_PERFORMANCE_ACCEPTANCE_FINAL.md` | 仍有效 | [P0_PERFORMANCE_ACCEPTANCE_FINAL.md](acceptance/P0_PERFORMANCE_ACCEPTANCE_FINAL.md) |
| [UI02_P0_R2_DECISION_REGISTER.md](plans/UI02_P0_R2_DECISION_REGISTER.md):51 | `P0_PERFORMANCE_ACCEPTANCE_FINAL.md` | 断链 · 跨类 | [P0_PERFORMANCE_ACCEPTANCE_FINAL.md](acceptance/P0_PERFORMANCE_ACCEPTANCE_FINAL.md) |
| [UI02_P0_R2_DECISION_REGISTER.md](plans/UI02_P0_R2_DECISION_REGISTER.md):52 | `WAREHOUSE_LAYOUT_FINAL_DESIGN.md` | 断链 · 跨类 | [WAREHOUSE_LAYOUT_FINAL_DESIGN.md](research/WAREHOUSE_LAYOUT_FINAL_DESIGN.md) |
| [UI02_P0_R2_DECISION_REGISTER.md](plans/UI02_P0_R2_DECISION_REGISTER.md):53 | `WAREHOUSE_COORDINATE_FINAL_SPEC.md` | 断链 · 跨类 | [WAREHOUSE_COORDINATE_FINAL_SPEC.md](research/WAREHOUSE_COORDINATE_FINAL_SPEC.md) |
| [UI02_P0_R2_DECISION_REGISTER.md](plans/UI02_P0_R2_DECISION_REGISTER.md):54 | `FORKLIFT_REPLAY_TIME_MODEL_FINAL.md` | 断链 · 跨类 | [FORKLIFT_REPLAY_TIME_MODEL_FINAL.md](research/FORKLIFT_REPLAY_TIME_MODEL_FINAL.md) |
| [UI02_P0_R2_DECISION_REGISTER.md](plans/UI02_P0_R2_DECISION_REGISTER.md):55 | `WAREHOUSE_RESOURCE_CAPACITY_ANALYSIS.md` | 断链 · 跨类 | [WAREHOUSE_RESOURCE_CAPACITY_ANALYSIS.md](research/WAREHOUSE_RESOURCE_CAPACITY_ANALYSIS.md) |
| [UI02_P0_R2_DECISION_REGISTER.md](plans/UI02_P0_R2_DECISION_REGISTER.md):56 | `UI02_P1_IMPLEMENTATION_PLAN.md` | 断链 · 跨类 | [UI02_P1_IMPLEMENTATION_PLAN.md](reports/UI02_P1_IMPLEMENTATION_PLAN.md) |
| [UI02_P0_R2_DECISION_REGISTER.md](plans/UI02_P0_R2_DECISION_REGISTER.md):59 | `assets/ui02-p0-r2/index.html` | 断链 · 根相对资源 | [assets/ui02-p0-r2/index.html](../assets/ui02-p0-r2/index.html) |
| [UI02_P0_R2_DECISION_REGISTER.md](plans/UI02_P0_R2_DECISION_REGISTER.md):59 | `assets/ui02-p0-r2/design_calculation_results.json` | 断链 · 根相对资源 | [assets/ui02-p0-r2/design_calculation_results.json](../assets/ui02-p0-r2/design_calculation_results.json) |
| [UI02_P0_R2_DECISION_REGISTER.md](plans/UI02_P0_R2_DECISION_REGISTER.md):59 | `assets/ui02-p0-r2/CALCULATION_RECIPE.md` | 断链 · 根相对资源 | [assets/ui02-p0-r2/CALCULATION_RECIPE.md](../assets/ui02-p0-r2/CALCULATION_RECIPE.md) |
| [UI02_P1_IMPLEMENTATION_PLAN.md](reports/UI02_P1_IMPLEMENTATION_PLAN.md):15 | `assets/ui02-p0-r2/06_p1_architecture.svg` | 断链 · 根相对资源 | [assets/ui02-p0-r2/06_p1_architecture.svg](../assets/ui02-p0-r2/06_p1_architecture.svg) |
| [WAREHOUSE_COORDINATE_FINAL_SPEC.md](research/WAREHOUSE_COORDINATE_FINAL_SPEC.md):43 | `assets/ui02-p0-r2/07_slot_elevation.svg` | 断链 · 根相对资源 | [assets/ui02-p0-r2/07_slot_elevation.svg](../assets/ui02-p0-r2/07_slot_elevation.svg) |
| [WAREHOUSE_COORDINATE_FINAL_SPEC.md](research/WAREHOUSE_COORDINATE_FINAL_SPEC.md):98 | `assets/ui02-p0-r2/design_calculation_results.json` | 断链 · 根相对资源 | [assets/ui02-p0-r2/design_calculation_results.json](../assets/ui02-p0-r2/design_calculation_results.json) |
| [WAREHOUSE_LAYOUT_FINAL_DESIGN.md](research/WAREHOUSE_LAYOUT_FINAL_DESIGN.md):11 | `assets/ui02-p0-r2/index.html` | 断链 · 根相对资源 | [assets/ui02-p0-r2/index.html](../assets/ui02-p0-r2/index.html) |
| [WAREHOUSE_LAYOUT_FINAL_DESIGN.md](research/WAREHOUSE_LAYOUT_FINAL_DESIGN.md):11 | `assets/ui02-p0-r2/01_warehouse_top_view.svg` | 断链 · 根相对资源 | [assets/ui02-p0-r2/01_warehouse_top_view.svg](../assets/ui02-p0-r2/01_warehouse_top_view.svg) |
| [WAREHOUSE_LAYOUT_FINAL_DESIGN.md](research/WAREHOUSE_LAYOUT_FINAL_DESIGN.md):11 | `assets/ui02-p0-r2/02_rack_numbering.svg` | 断链 · 根相对资源 | [assets/ui02-p0-r2/02_rack_numbering.svg](../assets/ui02-p0-r2/02_rack_numbering.svg) |
| [WAREHOUSE_LAYOUT_FINAL_DESIGN.md](research/WAREHOUSE_LAYOUT_FINAL_DESIGN.md):11 | `assets/ui02-p0-r2/03_lane_slots.svg` | 断链 · 根相对资源 | [assets/ui02-p0-r2/03_lane_slots.svg](../assets/ui02-p0-r2/03_lane_slots.svg) |
| [WAREHOUSE_LAYOUT_FINAL_DESIGN.md](research/WAREHOUSE_LAYOUT_FINAL_DESIGN.md):11 | `assets/ui02-p0-r2/04_aisle_network.svg` | 断链 · 根相对资源 | [assets/ui02-p0-r2/04_aisle_network.svg](../assets/ui02-p0-r2/04_aisle_network.svg) |
| [WAREHOUSE_RESOURCE_CAPACITY_ANALYSIS.md](research/WAREHOUSE_RESOURCE_CAPACITY_ANALYSIS.md):20 | `FORKLIFT_REPLAY_TIME_MODEL_FINAL.md` | 仍有效 | [FORKLIFT_REPLAY_TIME_MODEL_FINAL.md](research/FORKLIFT_REPLAY_TIME_MODEL_FINAL.md) |
| [WAREHOUSE_RESOURCE_CAPACITY_ANALYSIS.md](research/WAREHOUSE_RESOURCE_CAPACITY_ANALYSIS.md):73 | `assets/ui02-p0-r2/design_calculation_results.json` | 断链 · 根相对资源 | [assets/ui02-p0-r2/design_calculation_results.json](../assets/ui02-p0-r2/design_calculation_results.json) |
| [WAREHOUSE_RESOURCE_CAPACITY_ANALYSIS.md](research/WAREHOUSE_RESOURCE_CAPACITY_ANALYSIS.md):73 | `assets/ui02-p0-r2/CALCULATION_RECIPE.md` | 断链 · 根相对资源 | [assets/ui02-p0-r2/CALCULATION_RECIPE.md](../assets/ui02-p0-r2/CALCULATION_RECIPE.md) |

> **已知限制**：若要求归档副本的链接也能直接点开，需修改冻结文档字节（超出 P0 授权），或改归档布局为扁平（与 D2「7 类归档」冲突），或引入目录联接（新风险、未采用）。此项留待 P0-D 删除阶段由主人一并决策。

## 6. 历史哈希清单（24 个文件）

以下文件把冻结文档名作为 `code_hashes` / `SHA256SUMS` / `changed_files` 的键，记录的是**整理前根目录**的相对路径。它们是历史快照，按字节保留，不用于当前源码身份校验（另见 `CONTRIBUTING.md` 附录 #13）。

- `acceptance/DATASET_MANAGEMENT_20261106_110055/changed_files.json`
- `acceptance/DATASET_MANAGEMENT_20261106_110055/source_after_sha256.json`
- `acceptance/DISPATCH_ENTRY_20261106_013127/SHA256SUMS.txt`
- `acceptance/DISPATCH_ENTRY_20261106_013127/before/delivery_manifest.json`
- `acceptance/POLISH_20261104_225219/change_manifest.json`
- `acceptance/RUN_MANAGEMENT_20261106_095213/changed_files.json`
- `acceptance/RUN_MANAGEMENT_20261106_095213/source_after_sha256.json`
- `acceptance/UI02_FINAL_20261104_235450/delivery_manifest.json`
- `acceptance/UI03_BROWSER_20261105_005718/delivery_manifest.json`
- `acceptance/UI04_DELIVERY_20261105_015023/delivery_manifest.json`
- `acceptance/UI05_BROWSER_20261105_022847/manifest.json`
- `acceptance/UI06_BROWSER_20261105_111603/manifest.json`
- `artifacts/dispatch-safety/RUN_20261108_234250_P0_B/source-and-input-after.json`
- `artifacts/dispatch-safety/RUN_20261108_234250_P0_B/source-before.json`
- `artifacts/dispatch-safety/RUN_20261109_000531_P1/source-and-input-after.json`
- `artifacts/dispatch-safety/RUN_20261109_000531_P1/source-before.json`
- `artifacts/dispatch-safety/RUN_20261109_002403_ENABLE_8611/pre-enable.json`
- `artifacts/dynamic-demo/RUN_20261109_013238/app-causal/assets/ui02-p0-r2/delivery_manifest.json`
- `artifacts/dynamic-demo/RUN_20261109_013238/app-causal/delivery_manifest.json`
- `artifacts/dynamic-demo/RUN_20261109_013238/app/assets/ui02-p0-r2/delivery_manifest.json`
- `artifacts/dynamic-demo/RUN_20261109_013238/app/delivery_manifest.json`
- `artifacts/dynamic-demo/RUN_20261109_013238/protected-before.json`
- `assets/ui02-p0-r2/delivery_manifest.json`
- `delivery_manifest.json`

## 7. 恢复方式

整理前的 59 份冻结文档 + 两份活跃文档已备份到**工作区之外的独立位置**：

```text
D:/AAAAA_Training Program/showcase-workbench-backups/20261112-233748/
```

恢复脚本：[`restore.py`](../artifacts/structure-governance/P0-20261112-233748/restore.py)，用法：

```text
python -B artifacts/structure-governance/P0-20261112-233748/restore.py \
  --backup "D:/AAAAA_Training Program/showcase-workbench-backups/20261112-233748" \
  --target "D:/AAAAA_Training Program/showcase-workbench" --verify-only
```

已完成的独立备份演练：61/61 恢复成功、59 份冻结文档哈希与原件全等，见 `p0-d8-backup-report.json`。

**P0-D 隔离区（一键移回原件）**：`D:/AAAAA_Training Program/showcase-workbench-quarantine/20261113-013239/`，含 59 份原件本体（平铺）、`quarantine-manifest.json`、`restore_quarantine.py`。

```text
python -B "D:/AAAAA_Training Program/showcase-workbench-quarantine/20261113-013239/restore_quarantine.py" \
  --target "D:/AAAAA_Training Program/showcase-workbench" --verify-only
```

去掉 `--verify-only` 即执行恢复；脚本不删除隔离区文件。隔离恢复演练 59/59 通过、哈希全等，见 `artifacts/structure-governance/P0D-20261113-013239/restore-drill.json`。

## 8. 状态

- 阶段：**P0-D-1 可恢复隔离完成、D-2 验收完成；最终清理（永久删除隔离区）未执行**，需第三次授权。
- 根目录条目数：整理前 118 → 复制后 119 → 3D 方案后 120 → **隔离后 61**；`.md` 从 62 降到 3。
- 原始文件未丢失、字节未变；隔离区 / `docs/` 副本 / 独立备份三处逐项 SHA-256 全等。
- 根目录冻结原件已清空，但**文件本体完整保留在隔离区**，可一键移回。
- 全过程未修改 Vite 配置、未迁移 `scripts/`、未创建 `docs/active/`、未重启服务、未改动 git 状态、未做任何源码重构；**未执行任何永久删除**。


## 当前新增契约

- [社会运力费用契约V1](contracts/SOCIAL_FLEET_COST_CONTRACT_V1.md)

- [三类打包装载单元v2](contracts/LOADING_UNITS_V2.md)：四表模板、六规格、整单、承压与人工辅助工序。
