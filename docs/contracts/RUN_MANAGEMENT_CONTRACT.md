# 运行管理接口与数据契约 v1

运行管理仅保存展示名称、备注和回收站状态。原始Run编号、数据集、输入快照、策略绑定、计算状态及结果沿用原契约。

## 持久化

`showcase.sqlite3` 新增表 `run_management`：

| 字段 | 类型与含义 |
|---|---|
| run_id | 主键，外键引用run.id |
| display_name | 非空文本，默认空，最多80个Unicode字符 |
| note | 非空文本，默认空，最多1000个Unicode字符 |
| trashed_at | 北京时间ISO时间或NULL；NULL表示正常记录 |
| updated_at | 北京时间ISO时间，记录最近一次实际变更 |

名称和备注保存时裁剪首尾空白，内部换行保留。名称允许重复。缺少管理记录时，按空名称、空备注、正常状态读取；只读查询不会建立或更新表。表结构由调度服务初始化时增量创建。

## 接口

- `PATCH /api/runs/{id}/metadata`：JSON字段为 `display_name`、`note`，允许仅更新其中一个。拒绝未知字段、非文本及超长输入。返回 `run_id`及管理字段。
- `POST /api/runs/trash`：正文 `{"run_ids":["RUN-..."]}`。返回 `run_ids`、`visibility:"trash"`。
- `POST /api/runs/restore`：相同正文，返回 `visibility:"active"`。恢复本身不启动计算。
- `GET /api/archive/catalog?visibility=active|trash`：默认active。名称和备注参与现有搜索，正常档案统计排除回收站Run。
- `GET /api/runs`：只列出正常运行；运行查询增加名称、备注和回收站字段。

批量ID去重后在同一事务中处理。存在无效或缺失ID时整批拒绝；移除列表含排队中或计算中的Run时整批拒绝。重复移除、重复恢复返回成功，保持原时间戳。名称和备注可在运行期间修改。

错误响应包含 `error`、`code`、`run_ids`。无效输入400；运行不存在404；运行状态冲突409。回收站Run的业务读取、启动和回放进度保存返回409及 `code:"RUN_TRASHED"`。

## 一致性

开始计算和移入回收站使用同一个调度锁；管理写入再使用SQLite `BEGIN IMMEDIATE`。正常运行查询、仓储上下文、事件索引查询、分析、装载及档案读取共同检查管理状态；分析缓存命中前检查Run状态。

档案回收站列表内部允许读取冻结输入计算概要；业务详情仍要求恢复后访问。报告历史按Run状态过滤，已有导出文件保留。

前端通过管理成功事件刷新运行状态和档案；服务端409由共享错误处理通知全局页面显示恢复入口。操作列在窄窗口固定于右侧。

## 验证

聚焦测试：`test_run_management.py`、`test_run_management_http.py`。关联回归：档案、调度入口、分析、事件、单车装载、仓储及仓储前端响应处理。使用独立测试数据库与固定模型，不通过这些测试执行原生调度求解。

验收记录：`acceptance/RUN_MANAGEMENT_20261106_095213/`。
