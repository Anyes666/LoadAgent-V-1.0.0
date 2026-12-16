# 临沂货物重构与仓库适配的档案核验

> 本页中的历史批次和本地路径仅供档案定位，受控输入及交付物单独保管。可独立运行的内容见[分支指南](../../docs/research/linyi-simulation/README.md)。

研究报告（本地 `docs/research/临沂货物适配_LY-CARGO-FIT-1.2/临沂企业货物重构与自动化仓库适配研究.md`） · 本地阅读版（本地 `docs/research/临沂货物适配_LY-CARGO-FIT-1.2/临沂企业货物重构与自动化仓库适配研究.html`） · 验收记录（本地 `acceptance/临沂货物适配_20261214_152000/验收包/report/EXPERIMENT_REPORT.md`）

## 输入与版本

这里的脚本只读企业原表、已冻结的开发档案、教学场景源文件与历史轨迹。所有命令在工作台根目录运行。正式结果有三个互相引用、相互隔离的批次。

| 版本 | 对应批次 | 用途 |
|---|---|---|
| LY-CARGO-FIT-1.2 | `RUN_20261214_160935_fit` | 2026 年固定 1,399 票及既有历史参照，核查原行、等效件、分托、设备和敏感性 |
| LY-CARGO-EVIDENCE-1.0 | `RUN_20261214_162745_evidence` | 2025 年开发时钟遮盖、历史关联和模型匿名工况 |
| LY-CARGO-TRIP-SCOPE-1.0 | `RUN_20261214_163301_trip` | 同一 51 个登记批次的货量及毛利口径 |

在本机运行时，需要工作台上级的企业数据目录、开发期父档、对应的工作台本地归档和历史验收资料。各入口检查输入摘要。只有受控原档和源代码一起可用时才具备逐行复算条件。只读报告无需安装运行环境。主批使用 Python 3.10.11、openpyxl 3.1.5、pyarrow 24.0.0、OpenJDK 17.0.19、本机 Maven 库内 Jackson 2.15.4 三个包。图表、浏览和工作簿用到的依赖与数值计算分开。没有修改项目依赖或锁文件。

## 运行与隔离

以下命令分别运行测试、主批、附批及批次口径复核。通配符示例按 Git Bash 书写。运行会建立新的结果目录。固定附批仍引用原主批，最后一个程序仍引用原附批，不会自动选择时间最新的文件夹。

```bash
python -B -X utf8 -m pytest -p no:cacheprovider -q tests/test_linyi_cargo*.py
python -B -X utf8 -m experiments.linyi_cargo_fit.run
python -B -X utf8 -m experiments.linyi_cargo_evidence.run
python -B -X utf8 -m experiments.linyi_cargo_evidence.run_trips
```

新的主批只需要和原主批的 summary.json 作结构化比较。若要改用新父批，应单独建版、核验父批状态和输入及逐行组成的一致性，再显式登记父批 ID、摘要及差异。现存父批和结果始终保留。初版只有贴标精度检查，后续加入抓放中心，最终版改为仅查档案。不可将旧版数量当成现行结果。

- 主批的 inputs.py、file_links.py、file_evidence.py、history_check.py 分别处理原行、跨表、旧档及时钟、同名分布。coding.py 的标签仅用来分组。physics.py、study.py、sensitivity.py 负责确定性重构和条件判定。reference.py、center_probe.py、diagnostics.py 核对原教学核心及运动口径。verify.py 回读成员、余额和实际字段空值。
- 附批在同级 linyi_cargo_evidence 目录。clock_mask.py 仅用前段拟合。linked_timing.py 只认可直接键和同站。unit_probe.py 使用匿名模型箱规逐件核验。combine.py 按所有子托通过的条件归并。trip_scope.py 对同批次的两种毛利计算使用共同分母，不重复汇总。
- 工作台只留聚合证据及代码。逐票和逐托数据位于企业数据目录内独立的派生目录 LoadAgent_临沂货物适配_DEV。原表行号和内部键只在受控区查询。模型箱规文件与轨迹也在受控区。不要将其复制到代码库或公开材料。

## 逐票工作簿

主批清单中的 private_output 定位受控记录。现有成品在企业数据目录的 LoadAgent_临沂货物适配_DEV/复核工作簿_20261214_160935/v1/ 内。此处 v1 是工作簿的导出序号，研究规则为 LY-CARGO-FIT-1.2。

```bash
batch=RUN_20261214_160935_fit
book="../企业数据/LoadAgent_临沂货物适配_DEV/复核工作簿_20261214_160935/v1/临沂货物适配_企业档案逐票核查.xlsx"
python -B -X utf8 -m experiments.linyi_cargo_fit.verify_workbook "$batch" "$book"
```

如在相同环境重建，使用已能解析 @oai/artifact-tool 的 Node 运行时。也可用环境变量 SHEET_LIB 指向已安装包的 node_modules 目录。对一个全新导出序号执行 `node experiments/linyi_cargo_fit/workbook.mjs "$batch" v2`，若目录已存在会拒绝覆盖。导出后使用本机工作簿格式工具设置垂直居中、概览单页宽和 1 至 6 行的打印重复标题，再对新路径运行回读。最终成品已经做过这些步骤。原始样式检查日志与受控工作簿同目录，聚合回读结果见检查日志（本地 `acceptance/临沂货物适配_20261214_152000/验收包/logs/workbook.json`）。

## 图表与离线阅读页

已完成的正文由 Markdown 编写，图 2 为流程示意图，其余各图可从相应批次重绘。绘图脚本使用本机 Matplotlib 和中文字体，离线阅读页使用 markdown2、BeautifulSoup 和内嵌 PNG 文件。重绘会改写文档目录的同名图或 HTML，不改变批次记录。图文件的写入时刻、字体与具体渲染器可能影响逐字节摘要。

```bash
main=artifacts/linyi_cargo_fit/RUN_20261214_160935_fit
detail=artifacts/linyi_cargo_evidence/RUN_20261214_162745_evidence
python -B -X utf8 -m experiments.linyi_cargo_fit.plot_archive "$main"
python -B -X utf8 -m experiments.linyi_cargo_evidence.plot_flow
python -B -X utf8 -m experiments.linyi_cargo_fit.plot_results "$main"
python -B -X utf8 -m experiments.linyi_cargo_evidence.plot_cycle "$detail"
python -B -X utf8 -m experiments.linyi_cargo_evidence.plot_clock "$detail"
python -B -X utf8 -m experiments.linyi_cargo_evidence.paper_view
```

本组实验没有调度求解、现场测量、AnyLogic 图形界面重跑、React 新回放或企业整仓联调。失败工况与未识别票都在原分母内保留。不得将程序成功退出解释成所有试验工况均通过。
