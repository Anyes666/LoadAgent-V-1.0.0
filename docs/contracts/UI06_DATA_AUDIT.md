# UI06 数据审计 · 2026-11-05

P0只读检查后进入实施。独立工作台8611/8612，目录showcase-workbench；原工程与工作区既有改动保留。

输入SQLite保存9个Dataset、3个Run。三个run.status均为未开始，CHECK也只允许此值。完整Run RUN-6fc2a100e1a6另存COMPUTED规划结果：3记录、3单、17件、17位置、170kg、17m³、V0001内部6×3×1m。其余两Run有虚拟仓储结果；企业DS-253620cd6609存在货物预览，9223票、无车辆。attempt目前为空。

状态来源按字段原值展示；规划结果是否保存、回放游标和业务异常分别展示。不存在的已停止/已完成事实不补写。读取列表不以算法成功过滤，隔离测试夹具覆盖停止/异常状态。

UI05 LoadingService已验证坐标生产契约、原引用、米制映射和朝向；UI03 normalize可复用保存事件的业务投影；UI04 AnalysisService可复用质量规则。导出不调用模型与算法。

现有Store/WarehouseStore常规连接未启用query_only，UI06使用只读子类覆盖连接，以mode=ro及PRAGMA query_only=ON访问，跳过建表构造。事件使用现有normalize，不创建/刷新索引。

基线哈希见本轮acceptance/UI06_*/baseline.json。审计未修改业务数据。
