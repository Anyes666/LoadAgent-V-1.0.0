# 第 24 轮｜原生运行记录

本批唯一正式执行正常退出，完成 24 个主臂与 1 个预约字段机制探针。代码与方法先冻结，再分别经种子、输入及正式世界放行。原生、廉价筛查和承托追加三臂使用同一批冻结输入。原生运营结果、方法预算与停止结论见 [研究对照报告](Study.md)。

| 前缀 | 均摊后缀逐票与车次 | 集中后缀逐票与车次 |
| --- | --- | --- |
| P01 | 逐票及结尾（归档 `RUN_20261202_030600_dynamic-partial/simulation/worlds-01/P01/balanced/native/audit.json`）、车次（归档 `RUN_20261202_030600_dynamic-partial/simulation/worlds-01/P01/balanced/native/trips.csv`）、分币账（归档 `RUN_20261202_030600_dynamic-partial/simulation/worlds-01/P01/balanced/native/costs.csv`） | 逐票及结尾（归档 `RUN_20261202_030600_dynamic-partial/simulation/worlds-01/P01/concentrated/native/audit.json`）、车次（归档 `RUN_20261202_030600_dynamic-partial/simulation/worlds-01/P01/concentrated/native/trips.csv`）、分币账（归档 `RUN_20261202_030600_dynamic-partial/simulation/worlds-01/P01/concentrated/native/costs.csv`） |
| P02 | 逐票及结尾（归档 `RUN_20261202_030600_dynamic-partial/simulation/worlds-01/P02/balanced/native/audit.json`）、车次（归档 `RUN_20261202_030600_dynamic-partial/simulation/worlds-01/P02/balanced/native/trips.csv`）、分币账（归档 `RUN_20261202_030600_dynamic-partial/simulation/worlds-01/P02/balanced/native/costs.csv`） | 逐票及结尾（归档 `RUN_20261202_030600_dynamic-partial/simulation/worlds-01/P02/concentrated/native/audit.json`）、车次（归档 `RUN_20261202_030600_dynamic-partial/simulation/worlds-01/P02/concentrated/native/trips.csv`）、分币账（归档 `RUN_20261202_030600_dynamic-partial/simulation/worlds-01/P02/concentrated/native/costs.csv`） |
| P03 | 逐票及结尾（归档 `RUN_20261202_030600_dynamic-partial/simulation/worlds-01/P03/balanced/native/audit.json`）、车次（归档 `RUN_20261202_030600_dynamic-partial/simulation/worlds-01/P03/balanced/native/trips.csv`）、分币账（归档 `RUN_20261202_030600_dynamic-partial/simulation/worlds-01/P03/balanced/native/costs.csv`） | 逐票及结尾（归档 `RUN_20261202_030600_dynamic-partial/simulation/worlds-01/P03/concentrated/native/audit.json`）、车次（归档 `RUN_20261202_030600_dynamic-partial/simulation/worlds-01/P03/concentrated/native/trips.csv`）、分币账（归档 `RUN_20261202_030600_dynamic-partial/simulation/worlds-01/P03/concentrated/native/costs.csv`） |
| P04 | 逐票及结尾（归档 `RUN_20261202_030600_dynamic-partial/simulation/worlds-01/P04/balanced/native/audit.json`）、车次（归档 `RUN_20261202_030600_dynamic-partial/simulation/worlds-01/P04/balanced/native/trips.csv`）、分币账（归档 `RUN_20261202_030600_dynamic-partial/simulation/worlds-01/P04/balanced/native/costs.csv`） | 逐票及结尾（归档 `RUN_20261202_030600_dynamic-partial/simulation/worlds-01/P04/concentrated/native/audit.json`）、车次（归档 `RUN_20261202_030600_dynamic-partial/simulation/worlds-01/P04/concentrated/native/trips.csv`）、分币账（归档 `RUN_20261202_030600_dynamic-partial/simulation/worlds-01/P04/concentrated/native/costs.csv`） |

验收后的方法臂逐票、车次、费用和实际事件均与对应原生文件逐字节一致。两方法各只有均摊带计算一次首开装，集中带在同一公共输入指纹下重放，因此处理器与墙钟汇总只纳入实际运行的核。记账采用原生 `COST_BOOKED` 和费用表逐笔对齐，交通费按实际起运线路/车型，等待费按原生时钟。证据见 比较及计时原件（归档 `RUN_20261202_030600_dynamic-partial/simulation/report-business-audit.json`） 和 正式汇总（归档 `RUN_20261202_030600_dynamic-partial/simulation/worlds-01/summary.json`）。

## 已执行的入口与范围

```powershell
$r24 = 'artifacts/research-initiative/RUN_20261202_030600_dynamic-partial'
python -B -X utf8 "$r24/simulation/dense_worlds.py" --run --inputs "$r24/simulation/frozen-inputs" --release "$r24/reviewer/world-release.json" --output "$r24/simulation/worlds-01"
```

公开开发世界共 7 个。预约字段开发 2 个，首开装同输入三臂 3 个，共同指纹重放开发 2 个。正式原件未重跑。证据见 开发预约探针（归档 `RUN_20261202_030600_dynamic-partial/simulation/dev-01/dev-summary.json`）、开发三臂范围（归档 `RUN_20261202_030600_dynamic-partial/simulation/dev-02-start/scope.json`）、开发共享动作（归档 `RUN_20261202_030600_dynamic-partial/simulation/dev-03-cache/concentrated/stage-record.json`） 和 正式退出记录（归档 `RUN_20261202_030600_dynamic-partial/simulation/execution-01.txt`）。

证据入口为 冻结源码（归档 `RUN_20261202_030600_dynamic-partial/simulation/freeze.json`）、种子放行（归档 `RUN_20261202_030600_dynamic-partial/reviewer/seed-release.json`）、输入指纹（归档 `RUN_20261202_030600_dynamic-partial/simulation/frozen-inputs/input-manifest.json`）、研究负责方运行放行（归档 `RUN_20261202_030600_dynamic-partial/pi/pre-run-release.json`） 和 独立运行放行（归档 `RUN_20261202_030600_dynamic-partial/reviewer/world-release.json`）。
