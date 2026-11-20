# 双入口接口与持久化契约 v1

## 接口

- GET /api/strategies 返回 S1、COST_NATIVE 的可用状态、版本及 `input_guide`。S1 的专线、参考车型和车辆上限来自能力探针。
- GET /api/template 下载基础双表。使用 `?strategy=S1` 或 `?strategy=COST_NATIVE` 下载策略模板，原有双表名称和基础列保持兼容。
- POST /api/run-drafts {strategy_id}：创建锁定策略草稿；没有默认策略。
- GET/PATCH /api/run-drafts/{id}：恢复／绑定dataset_id及config；策略不可变，冻结草稿只读。
- POST /api/run-drafts/{id}/preset：仅COST合成输入显式选择原受控预设。
- POST /api/run-drafts/{id}/preflight：available、issues[{code,message}]、数量和身份；不执行求解。
- POST /api/runs {draft_id}：通过预检后原子创建旧run行、快照及dispatch_binding；重复提交返回同一Run。
- POST /api/runs/{id}/start {auto_accept:true,strategy_id?}：202，幂等返回同一任务，复核输入、配置及源码指纹。
- GET /api/runs及/api/runs/{id}：有效状态、绑定策略、实际入口、版本、时间、失败说明及结果摘要。

新Run不允许通过/api/warehouse/start旁路计算。旧结果读取兼容，旧无身份Run不能作为新调度运行启动。

## 配置与状态

config.schema=showcase-dispatch-config-v1；warehouse复用现有参数。options中策略必须匹配绑定，S1保留参考计费确认与三个作业／时间参数。COST附录含费用profile、订单身份／就绪／截止／质量包装确认、车辆报价与窗口、operations资源日历及拼单策略。

时间用带+08:00的ISO字符串，费用按原生整数分；原始米转换为厘米仅发生于Adapter。每物理件对应一个HU及Placement，业务货物记录ID与物理件ID映射保留。质量、包装、就绪与未来预测均有明确配置依据；未来事实按时钟投递。

### P0 调度输入与容量

- S1 使用显式的易碎、紧急、鲜活、堆叠、旋转、承压标志。Excel 布尔值、数值 0/1、是/否及 yes/no 均转为布尔值。仿真报价为有限正数，历史运费独立保留。
- COST 保留实测、申报、合成三种尺寸来源。允许堆叠的货物须明确可承压。费用和作业配置记录依据，资源与拼单配置使用原生校验。车次费用以整数分输入，合法零值与未知值分开。初始事件最多 512 条，单车次执行反馈最多 256 条。
- 两种策略从冻结计划提取车厢尺寸、载重、声明容积与 Excel 来源行。结果中的 `vehicle_capacities` 按车辆 ID 记录声明容积、几何容积和两者的较小值。声明容积低于几何容积时，预检返回 `VEHICLE_VOLUME_UNSUPPORTED` 并定位车辆。装载后检使用冻结货物的单件重量和体积。

### P1 策略模板与向导

- S1 模板附六项货物属性和仿真报价列。COST 模板附易碎、堆叠、旋转、承压列，逐车费用、订单就绪和截止、拼单及资源继续填写在运行配置附录。
- 向导在策略锁定后提供对应模板，并显示数据来源、数据集版本、文件指纹及策略版本。相同类型的逐车阻断可展开查看全部车辆和 Excel 行号。冻结资格以当次预检为准。

状态：未开始→排队中→计算中→完成／部分完成／阻断／失败；服务重启将排队中或计算中记录标为已中断。旧run.status不重写，有效状态来自dispatch_job。完成仅指完整仿真结果，不将播放游标当计算状态。

## 隔离与恢复

dispatch_binding禁止更新／删除；原输入快照触发器保留。计算单槽排队，各Run独立目录、独立进程、独立InventoryStore。COST自动接受须启动授权，逐次建议／接受／反馈保存在原生事件日志。失败不回退S1。

改动只增表。恢复旧代码时保留新增数据；原库备份不自动覆盖实施期间的新业务记录。日常入口、8611／8612端口和原工程读取关系不变。
