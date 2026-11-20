# 工作区归档索引

本轮整理于 2026-11-20，批次为 `RUN_20261120_215604_workspace-cleanup`。归档目录位于 `D:\AAAAA_Training Program\备份\showcase-workbench-历史归档\RUN_20261120_215604_workspace-cleanup`，其中各项沿用原工作区内的相对路径。

| 原路径 | 文件数 | 归档大小（MiB） |
| --- | ---: | ---: |
| `artifacts/enterprise-ui` | 49 | 1009.9 |
| `artifacts/runtime-audit` | 1,924 | 780.2 |
| `artifacts/cost-v2-staging-ab` | 1,872 | 436.6 |
| `artifacts/warehouse-motion` | 643 | 374.0 |
| `artifacts/workbench-consolidation/20261120-isolated` | 5,170 | 272.1 |
| `ChatGPT 图像 2026年11月18日 15_59_04.png` | 1 | 0.5 |
| `.pytest_cache` | 5 | 0.0 |

`manifest.json` 记录每个原文件的大小与 SHA-256。已逐项比对归档前后内容。需要恢复时，先据清单验证，再将选定档案复制到原位置，避免覆盖后续版本。当前工程继续使用 `runtime/`、根 `node_modules/` 和现行构建。三维方案已归入 [docs/plans](plans/3D_REFACTOR_PLAN.md)。

原位置保留了运行核查报告、隔离测试结果和浏览器验收结果。完整测试库、旧源码复制件及运行日志随批次归档。
