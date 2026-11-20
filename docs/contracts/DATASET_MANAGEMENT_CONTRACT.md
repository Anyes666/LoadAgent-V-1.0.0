# 数据集管理契约 v1

## 数据与查询

`showcase.sqlite3` 增量建立 `dataset_management(dataset_id,trashed_at,updated_at)`。没有管理行即为正常数据集。旧数据、Run编号及输入快照沿用原值。`dataset_version_counter(sha,last_version)` 保留已用版本号；删除最高版本后再导入，版本号继续递增。

`dataset_purge_log(id,created_at,dataset_ids,manifest,backup_ref,status,cleanup_error)` 记录删除范围、备份相对路径及文件清理状态。该表是删除操作记录，完成删除后仍保留。

档案查询维持只读连接。普通数据集查询默认排除回收站，Run额外返回 `dataset_trashed_at`。父数据集状态覆盖正常页面可见性，独立Run的 `trashed_at` 不因父数据集移除或恢复而改变。

## API

| 方法与路径 | 参数与结果 |
|---|---|
| GET `/api/dataset-management/catalog` | `visibility=active\|trash`，默认active；`q`搜索文件名或编号，`page`从1开始，每页10条；含关联Run、规模和busy |
| GET `/api/dataset-management/original` | `dataset_id`；校验原文件SHA后，返回原始上传字节及UTF-8下载文件名；允许回收站数据 |
| POST `/api/dataset-management/trash` | `dataset_ids`，1至100个有效编号，去重后整批事务 |
| POST `/api/dataset-management/restore` | 同上；重复移除或恢复成功，保持原时间戳 |
| POST `/api/dataset-management/impact` | `dataset_ids`；返回关联范围、文件哈希清单、数量及token |
| POST `/api/dataset-management/purge` | 同一批dataset_ids、最新token、`confirmation:"永久删除"`；仅允许回收站数据 |
| GET `/api/dataset-management/operations` | 最近30次删除记录，含待清理状态及错误 |
| POST `/api/dataset-management/retry-cleanup` | `operation_id`；重试校验后清理，重复成功请求按成功处理 |

继续使用 `/api/template`、`/api/preview`、`/api/import` 导入。导入预览包含重复文件的回收站状态；保存为已有数据集时检查其状态。

错误含 `error,code,dataset_ids,run_ids`。输入无效400，记录不存在404，回收站访问、忙碌或影响范围变化409。主要code：`DATASET_TRASHED`、`DATASET_NOT_FOUND`、`DATASET_CONFLICT`、`IMPACT_CHANGED`、`EXPORT_NOT_FOUND`。旧分析缓存命中前检查状态。

## 并发、备份与删除

数据集管理与调度启动共用DispatchService的锁。开始导出、分析、仓储写入先登记活动计数，完成后释放；管理写入检查计数及关联Run排队/计算状态。影响范围读取和永久删除检查同样受锁保护。任一数据集缺失、任务忙碌或归属冲突，整批拒绝。

永久删除前使用SQLite backup API逐库备份，执行quick_check并保存备份SHA；关联文件逐个复制、校验。四库使用DELETE日志模式，经ATTACH开启一个BEGIN IMMEDIATE事务，取得各库写入保留锁并再次核对影响token，然后在数据库保持稳定时备份，最后执行删除。事务涵盖Run/草稿/绑定、导入行和文件BLOB、仓储进度与模型、事件和分析记录。版本计数器及操作记录保留。

`snapshot_no_delete` 的原SQL在同一事务内捕获、暂撤、删除选中快照并原样重建。其他写连接在事务期间不能写入；失败回滚恢复数据与触发器。普通路径继续由触发器保护快照。未修改原调度算法和业务规则。

数据库提交后按白名单清理计算及报告文件。仅允许 `runtime/dispatch/<Run或Preview>`、`runtime/adapter/<Run或Preview>` 和有匹配导出清单的报告UUID目录。路径须位于已知根内，拒绝符号链接/重解析点；逐文件检查当前内容与备份哈希。外部Excel不在清理范围。

文件清理失败返回 `files_pending` 和原因，可重试；完成返回 `complete`。报告中心同时排除已不存在的数据集，清理未完成的旧报告也不重新出现。导出下载和预览检查所属数据集和Run状态。

备份包含私有导入内容和关联记录，仅存本机，不自动上传或自动清除。多库恢复应从同一操作备份统一恢复；本轮提供回收站恢复及文件清理重试，备份恢复由人工维护。

## 页面同步与验证

入口为既有运行档案内的数据集管理页签及全局按钮，hash为 `#page-5?section=datasets`。管理成功事件刷新全局数据集/运行选择和档案；移除当前数据集清空选择。旧链接以明确错误提供管理入口。切换查询、范围和分页清空勾选，永久删除需范围预览和文字确认，确认窗口支持焦点约束和Escape取消。

测试：`tests/test_dataset_management.py`、`tests/test_dataset_management_http.py` 及受影响档案、调度、分析、事件、装载、仓储和运行管理回归。所有破坏性验证使用临时库或验收夹具库；记录在 `acceptance/DATASET_MANAGEMENT_20261106_110055/`。
