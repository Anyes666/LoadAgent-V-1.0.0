# UI03 场景联动契约 v1

使用现有hash路由扩展：`#page-1?dataset=<id>&key=<run或preview>&event=<原事件ID>`进入仓储；page-2为事件页。hash监听支持浏览器前进/后退，Dataset与key从同一来源传递。

事件页详情提供“在三维场景中定位”。目标由已标准化的原事件解析，不信任任意客户端时间或对象参数。第二页按dataset/key加载已保存模型，查找原event_id，暂停并定位原时刻。

对象映射：货物到场/装载→Cargo；有task_id的PUTAWAY/PICK→Forklift；STORED→对应逻辑分区的Rack/Slot；车辆到场/离场→Vehicle。无可靠对象时只定位时间。定位选中对象、摄像机聚焦及轮廓，时间轴聚合标记标出目标事件。

事件页按dataset/key在sessionStorage保存草稿与已生效筛选、排序、页码、每页条数、选中事件和列表滚动位置。返回后恢复UI并重新读取当前游标，状态随回放进度刷新。不同key不共享筛选与选中项。
