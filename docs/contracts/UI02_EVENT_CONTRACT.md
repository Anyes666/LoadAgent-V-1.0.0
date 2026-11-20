# UI02 事件契约 v1

事件保留id、kind、at（Unix秒，对外显示北京时间秒）、source_kind及适用的source_ref、cargo_id/vehicle_id。稳定排序为at、id，事件ID按确定性输入与阶段生成。回放按绝对逻辑时刻采样，无随机位置。

业务输入：CARGO_ARRIVAL、VEHICLE_ARRIVAL来自冻结输入；业务计算：Placement和装载顺序引用原服务输出。规划装载动画标记PLANNED_LOADING_REPLAY；离场标记原服务显式仿真规则，不显示为企业历史离场。

虚拟事件：UNLOAD、RECEIVE、PUTAWAY、STORED、PICK、STAGED、FORKLIFT_MOVE，统一VIRTUAL_WAREHOUSE。卸货、搬运、上架等秒数在开始前显示、由用户确认，属于演示参数。

货位、叉车任务、虚拟作业不得改变算法分配、装序或发车时刻。时间冲突记录CONFLICT并保留原业务时刻。未提供Placement或离场事件时只保留相应未知状态。

Run结果另存独立warehouse.sqlite3，关联原Run及输入快照哈希；输入数据库中的Dataset、RunInputSnapshot保持原值。企业单Sheet可在已保存Dataset上生成仓储预览，标记Dataset预览，不创建完整仿真Run。

输入业务身份与派生回放状态分别存储：第一页Run初始登记保持；第二页业务结果状态为COMPUTED/NOT_COMPUTED，播放中/已暂停及当前日期由持久化结果与游标计算。

离线虚拟拣选根据冻结配载结果预排，属于规划准备过程；保留原业务装车时刻。每件装入实例引用实际Placement和源装载顺序，聚合货物记录直到末件装入才进入已装车状态。虚拟货位在pick_start释放，stored_at记录虚拟存入时刻。

接口：GET `/api/warehouse/context?dataset_id=&run_id=`进行输入预检；GET `/api/warehouse/result?key=`恢复结果；POST `/api/warehouse/start`明确生成；POST `/api/warehouse/progress`保存游标。RunKey为原Run ID，Dataset预览为PREVIEW-加Dataset ID。已有结果的输入、仓储参数和业务参数冻结，变更需另建Run。
