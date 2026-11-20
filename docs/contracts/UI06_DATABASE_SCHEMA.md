# UI06 业务数据与只读契约 v1

showcase.sqlite3：dataset、import_batch、import_file、imported_order、imported_cargo、imported_vehicle、import_issue、run、run_input_snapshot。Run查询使用不可变快照并核对SHA。

warehouse.sqlite3：simulation保存模型/业务Placement/原事件、progress保存已有游标、attempt保存尝试异常。event_index.sqlite3为已有派生事件索引；agent.sqlite3为对话，本页不浏览/导出。

业务分类：数据集、运行记录、订单、货物、车辆、装载结果、作业事件、运行指标、数据质量。界面不显示SQL、技术表名、凭据、原始内部日志。

每个详情绑定dataset_id/key，单车绑定vehicle_id；只读Facade复用既有Adapter。列表是全局档案目录，选中详情与明细始终在单一上下文内。企业未建Run时用明确的数据集预览身份。

允许GET白名单分页/排序/字段过滤/详情及关联导航；导出POST只生成exports/ui06独立文件与导出清单，不写SQLite。没有编辑、删除或任意SQL接口。
