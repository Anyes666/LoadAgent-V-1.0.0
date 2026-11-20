# UI03 事件查询契约 v1

事实来源：UI02的simulation.payload.events；索引记录保留source_event原值。主键(key,event_id)，event_uid=key:event_id。索引派生类别、关联对象、简述和引用，不生成新的业务事件。

类别：cargo_arrival、vehicle_arrival、warehouse、loading、departure、exception。输入源按Dataset来源区分企业历史输入、合成演示计划、用户输入；虚拟仓储、规划装载回放、仿真执行结果分别标注。算法输出类仅在有相应原记录时出现。

时间按UTC+08:00秒显示。INPUT_PLAN为输入计划时间，企业已核验到场可注明原始入库时刻；VIRTUAL_WAREHOUSE为虚拟作业时刻；PLANNED_LOADING_REPLAY为规划装载回放时刻；BUSINESS_SIMULATION_RULE为仿真执行时刻。无企业实测装车/发车记录，不填企业实际作业时间。

status由当前key的progress.at动态计算：at<=cursor为已回放，否则待回放。当前时刻是同一显示秒的附加标签；异常只取已记录异常事件。筛选条件全部AND，时间区间闭区间，精确/部分编号匹配保留前导零。排序at、原始事件顺序，倒序同时倒转两个键。

基础接口：GET /api/events/context、/api/events、/api/events/detail。事件查询与详情必须提供dataset_id与key并校验归属，context允许仅按Dataset列出回放。分页只允许20/50/100。详情包含业务对象、明确的前后状态、源工作表/行号、输入快照、任务或Placement引用；生成时间无记录时明确显示未记录。

`context`可只给dataset_id列出可用回放；指定key时校验归属并返回当前游标、概览与筛选选项。`events`参数：q、match=exact/partial、start/end、category、source_type、status=played/pending/current/exception、lane、sort=asc/desc、page、size。`detail`额外要求event_id。时间边界为北京时间闭区间。

event_index.sqlite3含event_model元数据与event只读投影；索引覆盖(key,time,sequence)、category、source、lane及各编号。启动与新回放生成时同步，GET使用mode=ro与query_only，普通查询不回写缓存或业务库。
