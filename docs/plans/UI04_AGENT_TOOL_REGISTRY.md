# UI04 只读Agent工具注册表

统一上下文由后端绑定dataset_id/key/conversation_id，模型参数不允许覆盖。全部工具参数仅object_id、page、size，单页最多20条。

| 工具 | 事实来源 |
|---|---|
| get_current_run | 已验证Run/Dataset身份 |
| get_run_summary | 原输入/Placement/事件派生汇总与到场分布 |
| query_order | 当前输入订单精确查询 |
| query_cargo | 当前货物精确查询，历史运费null保留 |
| query_vehicle | 当前保存的分配与车辆能力 |
| query_placements | 原物理单元、厘米坐标、load_seq与结果引用 |
| query_events | 原event_index标准化记录分页 |
| query_risks | 确定性风险规则输出 |
| get_risk_detail | 当前risk_id、受影响对象与规则 |
| query_data_quality | 字段质量与来源检查 |
| get_dispatch_result | 当前已保存策略分配 |
| explain_dispatch_result | 整理已有分配/顺序，明确候选和替代方案缺项 |
| get_business_rules | 已登记规则依据与原报告缺项 |

工具输出包含scope、当前身份、结构化数据与事件证据。不存在对象返回total=0；模型不能补造。无SQL、文件、写数据、网络、算法计算工具。非法工具名、跨Run参数、size>20均拒绝。

每轮最多5次真实模型调用，工具执行最多12次；会话消息与工具输入/结果单独保存到agent.sqlite3。业务数据只读。13个工具均有独立子测试，另测拒绝越权、风险稳定与会话隔离。
