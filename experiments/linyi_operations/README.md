# LY-OPS-1.0 临沂仓运研究

> 本页中的历史批次和本地路径仅供档案定位，受控输入及交付物单独保管。可独立运行的内容见[分支指南](../../docs/research/linyi-simulation/README.md)。

研究日期为 2026 年 4 月 1 日，开发样本为 1,399 票。主时钟和经营口径见 [运行契约](contract.md)，有效参数见 [设计文件](design.json) 和 [专具参数](frames.json)。阅读研究报告（本地 `docs/research/临沂仓运校准_LY-OPS-1.0/临沂零担仓运校准与经营可行性检验.md`）。

## 输入、运行与复核

- 仍使用 LY-WH-1.0 的冻结票据。inputs.py 重读费用和货物筛查依据。frames.py 与 footprint.py 按原件组构造并复核专具。载具皮重及尺寸是假设。输入、收费表、映射、明细、可运行 AnyLogic 工程及离线页只在工作台外企业数据受控目录保存。
- native.py 生成两个 AnyLogic 8.9.10 个人学习版工程。Hub.java.txt 与前版共享工位模块。货物、订单、载具库存、分区容量、车辆使用离散事件时钟。金额及在途参照不进入原生引擎。禁止使用实车或调度结果替代核算。
- audit.py 核查时序、配对、库存、准入、资源和车内位置。gates.py 把历史复现与现行准入分开。readback.py 组装离线资料，不重跑时钟。handover.py 重新校验输入，导出 React 研究页面、台账和工程。React 源码位于 src/linyiOperations，与日常前端入口分离。
- paper.py 只为已经封存的父批次生成报告。正文含固定数值，父批次摘要变更会停止。relaxation.py 是事后面积必要条件。recount.py 从最终交付的 14 张 CSV 单独回算，并与文章汇总表核对。

## 最小复核

在工作台根目录中使用已配套的 Python、Node 与本地 TypeScript。以下命令检查代码和交付，无需启动桌面 AnyLogic。最后一条会生成新的只读复核批次，需保留原受控数据和工作台本地归档。

```text
python -B -X utf8 -m pytest -q -p no:cacheprovider tests/test_linyi_operations_recount.py tests/test_linyi_operations_relaxation.py
node --test tests/test_linyi_operations_rig.mjs
node node_modules/typescript/bin/tsc --noEmit
python -B -X utf8 -m experiments.linyi_operations.recount RUN_20261215_112433_handover RUN_20261215_114523_paper
```

完整运行的参数、源码快照、上游摘要和命令在工作台 artifacts/linyi_operations 的各批 manifest.json 中。本次通过的双原生批次为 RUN_20261215_104853_native 和 RUN_20261215_104944_native，后续核对未重复调用 AnyLogic。重新运行整仓实验须在授权范围内新建批次，不能覆盖原结果。已发货物的装载上界、装车几何和按时率均受当前模型约束，禁止实发。
