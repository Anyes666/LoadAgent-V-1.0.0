# UI03 数据来源与追溯

唯一事件事实：`warehouse.sqlite3 → simulation.payload.events`。第三页每行保留完整source_event原值，event_id与UI02相同；event_uid由key与event_id组合，跨Run隔离。

| 原来源 | 页面分类 | 时间含义 |
|---|---|---|
| INPUT_PLAN / 企业候选 | 企业输入计划 | 原计划时刻；已核验货物保留企业原始入库时间血缘 |
| INPUT_PLAN / 合成夹具 | 合成演示计划 | 合成输入计划时间 |
| INPUT_PLAN / 其他导入 | 用户输入计划 | 用户输入计划时间 |
| VIRTUAL_WAREHOUSE | 虚拟仓储仿真 | 显式虚拟作业参数编排时刻 |
| PLANNED_LOADING_REPLAY | 规划装载回放 | 原算法Placement与顺序对应的规划回放时刻 |
| BUSINESS_SIMULATION_RULE | 仿真执行结果 | 原作业服务显式仿真规则时刻 |

“算法输出”筛选仅匹配相应原记录。现有57条中没有独立算法生成事件，故该筛选为空；规划装载回放另列，不归为企业实测装车。

叉车ID、起终点与完成事件通过原task_id或(cargo_id,end)关联；车辆与货物装载按(cargo_id,vehicle_id,start/end,load_seq)精确关联原loads记录。保留物理单元ID、Placement引用、坐标和源序号。

输入快照SHA256与Run/Dataset归属在构建索引时核对。输入行号取已保存原始记录；车辆到场保留原source_ref工作表与行号。缺失字段显示未记录，事件生成时间没有来源则为空。

SIM-27D当前对应46,115条既有事件：9,223条货物到场、36,892条既有虚拟仓储事件。27天、四专线查询不改变来源，8票历史运费继续为null，车辆/装载/离场分类为0。

索引初建和新回放生成后由应用同步。普通GET查询使用SQLite只读连接，游标从原progress表读取；三维跳转仅使用第二页原进度保存能力，不改事件或输入。
