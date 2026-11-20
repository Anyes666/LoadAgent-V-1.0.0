# 独立仓储执行内核

入口支持 R1 的 P1-A1 单车夹具、P1-B 双月台夹具和 P1-C 异常恢复夹具。P1-B 由 FL-01 供托，FL-02、FL-03 分别服务月台 1、7，两个车次共享一个 B2 位。模型将 B2 和相交的通行段作为互斥资源，月台交接阶段允许与通道作业并行。设备、载具和月台接口使用仿真几何。

在 showcase-workbench 根目录运行，依赖见本目录的 `requirements.txt`。

```text
python -m warehouse_execution run --scenario tests/fixtures/warehouse_execution/b.json --p0 artifacts/warehouse-rack-p0/20261112-011041 --output artifacts/warehouse-execution-p1/<new-run>
python -m warehouse_execution replay --run artifacts/warehouse-execution-p1/<new-run>
python -m warehouse_execution resume --run artifacts/warehouse-execution-p1/<new-run>
python -m pytest -q tests/test_warehouse_execution_a1.py tests/test_warehouse_execution_b.py tests/test_warehouse_execution_c.py
```

使用 `a1.json` 可运行单车夹具。使用 `c.json` 运行异常恢复夹具，测试缺件、满位、载荷、事件重试和迟到、临停、晚取及 B2 在途取消。每次 `run` 核验冻结输入和路线后创建独立 SQLite 账本。`replay` 以只读方式核验已保存的确认事件和状态哈希，适用于兼容的历史账本。`resume` 按原输入和源码哈希校验后继续任务。`--fault before-commit|after-commit --fault-step <n>` 在指定提交边界注入进程中断。

每个完成的运行保存 `manifest.json`、`route_admission.json`、`ledger.sqlite3`、`events.jsonl`、`tasks.json`、`b2.json`、`resource_intervals.json`、`state.json` 和 `summary.json`。事件时间为已确认的逻辑时刻，预计时刻和临停后的修订另记。

[P1-B 验收](../artifacts/warehouse-execution-p1/20261112-021702-b-acceptance/P1-B-验收.md)

## P1-D 原表容量诊断

从 showcase-workbench 根运行，`--output` 指向新目录。

```text
python -B -m warehouse_execution capacity --request <冻结的request.json> --workbook <原2000票工作簿> --p0 <冻结P0目录> --equipment <P1-B归档scenario.json> --output <新证据目录>
python -B -m warehouse_execution replay --run <新证据目录>
python -B -m pytest -q tests/test_warehouse_execution_capacity.py
```

导入校验冻结文件哈希并逐件核对历史到货来源。该入口沿用 P1 已验收的设备和路线，采用整票、同专线同目的地、单车次顺序执行及后门中心线地板装载。输出包括逐件对账、逐票积压原因、车辆与合同费用、事件账本及最后一致检查点。执行分批提交，墙钟预算内预留结果复核和写盘时间。

