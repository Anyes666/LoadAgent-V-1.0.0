# UI02 Adapter审计 · P0

## 实施核验补充（2026-11-05）

真实原服务已在独立进程执行成功：3票合成完整计划，17件Placement及装序，57个业务/虚拟回放事件，车辆按原作业服务显式参数完成仿真离场。完整计划另建Dataset，原测试线夹具保持原值。

能力探测实际导入原服务并从`CalendarRun._new_session`构造调用读取S1；专线与车型集合来自原`calendar_plan`。没有增加不存在的策略选项。

写隔离覆盖文件创建/更新/移动/删除与SQLite连接；同时阻止外部命令、网络连接。SQLite只读URI按字节/文本统一解码后验证归属。越界写入探针被拦截，网络禁用条件下重新求解得到17件真实Placement。证据见`acceptance/UI02_FINAL_20261104_235450/`。

原服务输出实例ID通过`lane/order_id-piece_index`显式映射回Run中的Cargo ID；保留原物理单元ID、load_seq、源事件sequence和Placement版本引用。原历史运费未用作仿真报价；本轮完整S1运行限明确登记的合成计划，采用用户确认的原参考计费参数。企业费用证据契约仍需后续完整输入。

2026-11-04，只读核对本机BAT指向的 `Agent system/.Codex/worktrees/current-react-source-20261023`。原系统已有未提交修改，适配器记录实际文件哈希，不以HEAD替代源码身份。

| 能力 | 真实拥有者与结论 |
|---|---|
| 到场输入 | calendar_plan.normalize_plan，订单/车辆原始时刻，UTC+08:00 |
| S1调用 | calendar_runtime.CalendarRun._new_session固定调用InteractiveSession(strategy=S1,deep_check=block_space) |
| 策略集合 | InteractiveSession仅接受S0/S1；CalendarRun当前暴露S1。未发现可直接调用的统一策略注册API，展示适配器仅探测实际可调用入口 |
| 三维坐标 | precompute_driver.execute返回geometry_versions，源为已有业务方案 |
| 装载顺序 | domain/packing/loading_sequence.assign_physical_load_sequence，front_to_rear_support_aware_v1 |
| 装车与离场 | calendar_operations生成CARGO/VEHICLE作业事件，load_seconds/departure_seconds是显式仿真参数 |
| 持久化副作用 | CalendarRun在传入directory下创建history.sqlite3、CAL目录、journal与计算结果；不可使用原服务日常运行目录 |
| 预算 | 原precompute入口400票/800件/100车等既有限制，不提高阈值 |

现有3票合成夹具为测试线/测试车型，原v1入口要求已有专线及参考车型，且缺少明确业务属性。SIM-27D只有货物Sheet。两者均不能直接支撑完整S1动态装车，页面应给出缺项，允许单独生成明确标记的虚拟仓储回放。

接入方式：独立子进程，显式源路径、独立临时/输出根、禁写源目录与日常数据库；不调用已启动的8522服务。完整流程只在输入与原契约匹配时调用原服务；不得改名套入专线或用历史运费代替报价。
