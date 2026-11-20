# UI03 事件审计 · P0

日期：2026-11-05。对象：本独立工作台已保存的warehouse.sqlite3和现有React页面。

`RUN-6fc2a100e1a6`共57条：货物到场3、虚拟卸货3、收货暂存3、叉车上架开始3、上架完成3、拣选3、出库暂存3、车辆到场1、规划装载17、规划放置完成17、仿真离场1。企业预览`PREVIEW-DS-253620cd6609`有46,115条：9,223票，每票已有5条到场/仓储事件，没有车辆、装车和离场事件。

唯一事实来源是simulation.payload.events。现有数据库仅按simulation.key、progress.key建主键索引；不支持事件时间/对象字段直接索引。现有事件ID在Run内稳定，跨Run可重复，需要(key,event_id)联合身份。

任务保留task_id、forklift_id、cargo_id、origin、target、start/end；PUTAWAY/PICK有task_id，STORED/STAGED可按对象及完成时刻精确关联。装载事件可按车辆、货物、时刻、load_seq关联business.vehicles.loads，包含Placement引用、实际物理单元及源序号。

能力缺口：原事件未记录生成时间；不存在独立的“算法分配生成”“整车完成”“货位释放”“叉车完成”事件。第三页保留57条基准，不为这些名称增加事件；通过已存在的STORED/STAGED/PICK及业务结果引用解释作业。企业候选没有车辆事件。未知字段显示未记录。

当前第二页有时间跳转、货物/车辆查找、对象拾取、摄像机focus与分区选择，但没有外部事件定位参数、选中对象轮廓或时间轴定向高亮。根页面读取hash初始值，尚未监听浏览器前进/后退。

实现决定：新增可重建event_index.sqlite3，只读标准化已有事件；后端分页和组合筛选。启动及新回放生成后构建索引，普通查询不写数据库。第二页仅增加事件定位、轮廓与时间轴高亮接口；浏览器hash传递Dataset/key/event_id，前后导航恢复第三页会话状态。
