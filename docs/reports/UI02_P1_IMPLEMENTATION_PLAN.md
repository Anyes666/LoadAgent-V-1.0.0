# P1分阶段实施计划

任务：SHOWCASE-UI02-P0-R2　日期：2026-11-05　修订：P0-R2

状态：设计定稿，提交用户审核；P1代码实施尚未授权。

## 1. 优先级与准入

**先证明空间和资源，再做画面。** 用户审核P0-R2后，按P1-1→P1-2→P1-3→P1-4→P1-5→P1-6实施。已获得明确P1授权后按任务范围推进，不为阶段内常规细节重复申请；超出冻结布局/资源/数据含义的变化另行提报。

当前没有P1授权，本轮只交付设计和计算证据。P0数值检查通过的范围与待验证范围见坐标规范；性能全部NOT_RUN。

## 2. 模块与接口

[架构图](assets/ui02-p0-r2/06_p1_architecture.svg)

新增Python命名空间建议`warehouse_expansion/`，不向旧warehouse.py复制业务算法。

| 模块 | 输入→输出 | 职责 |
|---|---|---|
| source_reader.py | dataset/run引用→只读标准快照 | mode=ro、query_only；核对Run/Dataset/输入SHA |
| layout.py | 布局参数→WarehouseLayout/Rack/Slot | 固定米制空间和稳定ID |
| allocation.py | 货物+布局→CargoLocation | 专线连续分配、唯一性校验 |
| geometry.py | 实体包络/路径→碰撞报告 | 支撑、障碍、携货扫掠 |
| routing.py | AisleNetwork+起终点→路径 | 确定性路由及服务点 |
| time_model.py | 路径/层位/参数→动作阶段 | 距离、朝向、升降、取放、伸缩 |
| scheduling.py | 原始到场+两设备→PutawayTask | 任务队列、互斥和交通预约 |
| replay.py | 任务+时刻→ForkliftState/CargoState/InventorySnapshot | 确定性状态重建、事件索引 |
| storage.py | 新版本对象→新展示库 | 幂等版本写入、独立进度 |
| api.py | UI02请求→上述服务 | 新接口命名空间/api/warehouse-expansion/ |

前端新增`src/warehouseExpansion/`：types、ReplayClock、snapshotWorker、WarehouseScene、RackInstances、CargoInstances、ForkliftScene、LODController、SpatialCulling、CargoPicker、PanoramicPage、面板及样式。继续使用现有Three.js/OrbitControls，不引入第二套3D引擎。

组件入口保留src/WarehousePage.tsx的现有Props（datasetId/runId/onStatus/onRun/onDate/navigation）。后续仅在此UI02入口做版本分流；UI01/03/04/05/06组件和业务接口保持。旧事件ID按旧身份解释，走只读旧模型视图；不通过新布局重解释旧货架编号。该视图不得挂载旧progress写入副作用。

## 3. 数据隔离与API草案

新库建议runtime/warehouse_expansion.sqlite3，源库runtime/showcase.sqlite3与warehouse.sqlite3只读。P0未创建新库。

- layout(layout_version, params_sha, bounds, graph, content_sha)
- replay(replay_id, source_dataset_id, source_run_id可空, source_input_sha, source_file_sha, source_snapshot_sha, layout_version, replay_version, params_sha, status)
- cargo_slot_mapping(replay_id,cargo_id,order_id,rack_id,slot_id,position,arrival)，分别约束cargo_id/slot_id在同一replay中唯一。
- forklift_tasks(replay_id,task_id,device,phase_intervals,path,putaway_at,resource_release_at)
- virtual_events(replay_id,event_id,kind,origin,at,cargo_id,task_id)
- inventory_snapshots、replay_progress，均以replay_id隔离。

source_input_sha使用只读适配器对所用Dataset payload/Run快照按明确序列化计算的摘要；原文件SHA另存source_file_sha，两者不能混淆。Run模式额外保存并核验run_input_snapshot.sha。P0算表已登记文件SHA与payload SHA，正式新库需显式迁移为这两个字段，不能沿用歧义键名。

GET context/layout/replay/state/cargo-search为只读；POST plan为明确用户动作，生成新展示版本，POST progress只写新replay。无自动算法调用。不存在的新版本返回未生成，禁止GET中触发旧Store构造或新建源库。

写入新版本前先完整校验，事务内保存；相同输入/布局/参数幂等复用，改变参数创建新版本。生成失败仅在新展示状态中记录错误，不污染旧Run。原始到场事件只做带血缘的引用，新虚拟事件不回写UI03事件索引。

## 4. P1-1：空间模型

允许：新增layout.py、allocation.py、geometry.py、source_reader.py及对应tests/test_expansion_layout.py、test_expansion_source.py；更新本专项设计/验收文档。此阶段不改Three.js和业务入口。

交付：全量映射摘要、308架/9,240位校验、9,223映射唯一性、17空位、静态网格参数及9,223代理包络结果。

- 单元：编号、首尾/边界层位、支撑接触、重复ID拒绝、容量超限拒绝、输入打乱后映射不变。
- 集成：只读企业Dataset和Run快照两种身份；源库写操作被拒；源输入摘要前后一致。
- 浏览器：本阶段不涉及页面，NOT_APPLICABLE。
- 停止条件：重复分配、架/货物碰撞、支撑错误或来源不一致任一非零即停止进入P1-2。设计不能以“坐标唯一”代替包络验证。

## 5. P1-2：通道、时间及资源证明

允许：新增routing.py、time_model.py、scheduling.py和对应tests；仅内存规划/独立验收输出，正式落库留P1-4。旧warehouse.py/warehouse_api.py、算法、Run不改。

交付：所有服务点路径、路径长度、转角、实际模型扫掠、双车资源区间、路权预约、任务/放置/释放三种时间、正式资源容量表、最后上架及设备收尾时间。

- 单元：全部服务位可达；最短路同长稳定；底盘/携货/叉齿分阶段障碍检测；两设备互斥；同边相向/交叉口互斥；旧40秒未叠加；作业完成与设备释放分时。
- 集成：9,223真实到场任务；一次复算核对P0无交通基线，再加入预约；最密集相邻格位、停车阻挡、交叉口和队列极端场景无死锁；不同次序请求仍得到同一计划摘要。
- 浏览器：尚不以画面验收；如需路径示意，只读设计视图，不能生成旧回放。
- 停止条件：路径碰撞、时间冲突或死锁非零则不进入动画阶段；资源不足延长收尾并报告，不自动增加叉车。批准这两项空间/资源证据后才实施全量场景。

## 6. P1-3：全景渲染与搜索

允许：新增src/warehouseExpansion/静态渲染、模型/材质/拾取/相机/搜索模块；UI02入口WarehousePage.tsx及其局部CSS作必要连接；新增新命名空间只读layout/search接口时，backend.py仅增分发，不改其他接口。

保留旧WarehouseScene.tsx/warehouseState.ts供旧版本只读回看。连续仓库使用新坐标，不用旧zone取模；新默认视图为完整全景。

- 单元：instanceId/cargoId双向索引、LOD身份一致、包围盒相机拟合、精确/部分/多结果搜索。
- 集成：9,223实例容量与源记录一致、17空位、跨区定位、多条订单列表；切换相机不改时钟；旧导航按版本解释。
- 浏览器：真实Chrome两分辨率旋转/缩放/平移/双击/空白清选、全景/俯视/区域定位、货架/货物详情；端态全部货物可搜索定位。此处做功能验收，性能尚待P1-5/6。
- 证据：真实截图、可见性/实例计数、搜索交互记录。
- 停止条件：完整全景未通过前保留旧控件代码；新版全景通过后从新版UI移除52组入口。不得用截断实例改善表现。

## 7. P1-4：动态回放及独立存储

允许：新增replay.py、storage.py、api.py，前端ReplayClock/worker/时间轴/面板/叉车动画；backend.py仅注册新接口。新建独立展示库；不改源库表、旧progress或旧事件账本。

- 单元：arrival/卸货/取货/升降/放置/释放边界；UTC+08日期；前缀件数、记录数；正反向采样一致；两种源身份及幂等版本。
- 集成：首票到最后收尾、7月27日尾待上架、9,223/189,661终态；新库重启恢复；不同replay隔离；源SHA和旧进度不变。
- 浏览器：显式生成新版、播放/暂停、速度、日期、前后日、开始/结束、连续27天及收尾、搜索未到场货物、各层连续叉车动画；切页回开恢复新游标。
- 证据：新库结构/版本记录、事件来源、状态摘要、交互截图、源库只读与旧游标核对。
- 停止条件：源时间差异、错误库存、旧数据写入、事件混源或设备冲突出现时停止；不能继续以假动画验收。

## 8. P1-5：120 FPS优化

允许：仅本专项渲染/时钟/索引/worker/材质/标签/拾取模块，以及专用性能采样工具和报告。避免依赖升级；如确有必要先提报具体变更。

- 单元：LOD/culling身份和可见性计数；寻址索引；离屏或LOD切换后选中映射；CPU状态重建正确。
- 集成：全量9,223数据、时间索引与增量矩阵；无每帧全表扫描；React面板不约束动画；内存资源释放。
- 浏览器：先校准真实呈现采样链，再逐场景30s预热+180s测量。严格标准见P0_PERFORMANCE_ACCEPTANCE_FINAL.md。
- 证据：每轮原始帧数据、CPU/GPU/绘制/标签/阴影/拾取/GC分析、数据/质量配置和失败记录。
- 停止条件：120 FPS目标保持；未达标继续优化，不以60/30收尾，不隐藏大量货物。

## 9. P1-6：真实浏览器总验收

允许：本专项验收脚本、证据和文档；发现本专项缺陷时回对应阶段修正。其他页面只读回归，不擅自修复范围外问题。

- 单元/集成：只跑改动相关用例及版本/源保护核对，检查build；如新失败定位其实际路径。
- 浏览器：真实有界面Chrome，1920×1080、1440×900，各场景30s+180s，两分辨率完整27天+收尾，全部交互，≥120Hz实际设备，GPU/显示链路证据齐全。
- 回归：UI01计划、UI03原事件及定位、UI04证据、UI05 Placement和UI06原档案的身份/来源保持。界面只读回归使用隔离副本，避免打开旧UI02时改写原progress。
- 证据：验收逐项PASS/FAIL/NOT_RUN/NOT_VERIFIED，真实截图，空间与资源报告，帧数据、版本指纹、源输入/旧Run/旧进度前后核对。
- 停止条件：全部强制门禁满足才报告专项完成；完成后停止，不扩展页面。

## 10. 最终交付与回退

交付专项实现/浏览器/变更报告、设计文件、空间与交通检查、性能各轮数据、12类真实截图及新展示版本。回退只切UI02显示版本/取消新接口挂接，保留新增展示库和失败记录；源库、旧Run、旧布局及旧progress始终原位。

P1首批审核重点：①9,223个唯一无碰撞且可达的最终位置；②固定两台叉车、含路权预约后全部完成的时间。120 FPS最终门禁随后用真实全量场景证明。
