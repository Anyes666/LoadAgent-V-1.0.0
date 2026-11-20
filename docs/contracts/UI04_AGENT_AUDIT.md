# UI04 P0审计

2026-11-05。现有React按hash导航与懒加载；后端为本地Python HTTP服务，Dataset/Run快照、warehouse回放、event_index只读投影相互独立。

当前完整Run实际保存S1结果：3条货物、1辆车、17个Placement、57个事件。原业务模块cp_sat_allocator、cp_sat_multiday和cost_arrangements存在，但当前Run没有CPSAT或COST结果。第四页只解释当前保存的S1，不调用任何算法，不混用研究结果。

Placement包含record_id、physical_id、坐标/尺寸、load_seq、risk_tags及结果哈希引用。business含参数、源码哈希、作业事件及分配。未保存完整候选搜索与全规则报告，不能解释具体候选淘汰或承诺替代车辆可行。

企业Dataset只有货物和虚拟仓储预览：9,223条、46,115事件，无车辆或Placement。可做时间/专线分布、缺失及synthetic检查。

第二页复用原事件定位；第三页需增加来自第四页的目标event_id选择接口。DeepSeek经后端调用，密钥本地私有配置，官方模型列表实时探测。官方API支持流式与工具调用，具体选用已探测模型。


官方核对：[Chat Completions](https://api-docs.deepseek.com/api/create-chat-completion/)、[模型列表](https://api-docs.deepseek.com/api/list-models/)、[工具调用](https://api-docs.deepseek.com/guides/tool_calls/)。2026-11-05本机真实/models返回deepseek-flash与deepseek-v4-pro，本轮选择deepseek-flash；使用thinking disabled、后端流式chat/completions与函数工具回合。
