# M0架构审计与实施基线

审计目标为showcase-workbench（8611／8612），不是8521／8522日常主线。展示目录无Git；原源码定位由adapter.source_root读取原启动BAT，或显式LOADAGENT_SOURCE_ROOT。

原流程：导入→保存Dataset→创建无策略Run→仓储页选择参数→固定S1→保存回放。

S1链：adapter_worker → precompute_driver.execute → CalendarRuntime._new_session → InteractiveSession(S1, block_space) → DispatchEngine。
COST链：InventoryApplication.cost_advise／cost_loop → inventory_cost_runtime → RollingDispatchAdvisor.advise_inventory_cost → cost_arrangements.build_arrangements → verify_manifest。

原Run表status只能为未开始，Run输入快照不可更新／删除。warehouse.sqlite3分别保存simulation、progress、attempt；事件、分析和导出按Dataset及Run关联。

风险与对应实现：策略控件不等于真实路由→固定注册及执行路径计数；COST契约与原Excel不一致→Run配置附录；旧Run状态受限→增表覆盖有效状态；原库副作用→每Run原生InventoryStore及子进程写入边界；运行版本漂移→冻结源码指纹、启动及队列执行时复核。

前后端变更限定展示工作台，原算法只读。首次修改前源码副本、SHA256和SQLite在线备份位于本次acceptance/before及database_before。
