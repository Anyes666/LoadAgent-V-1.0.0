# UI01 数据隔离

数据库：本目录 `runtime/showcase.sqlite3`，使用绝对解析后的应用目录定位，不读取原系统数据库。

| 实体 | 存储 |
|---|---|
| Dataset | dataset，随机独立ID、文件指纹及版本、完整输入 |
| ImportBatch | import_batch |
| ImportFile | import_file，原始工作簿字节和SHA256 |
| ImportedOrder | imported_order，主键(dataset_id,order_id) |
| ImportedCargo | imported_cargo，主键(dataset_id,row_number) |
| ImportedVehicle | imported_vehicle，主键(dataset_id,row_number) |
| ImportIssue | import_issue |
| Run | run，仅允许未开始状态 |
| RunInputSnapshot | run_input_snapshot，完整输入JSON及SHA256 |

每次确认导入使用事务写入独立Dataset与批次。相同业务订单号可存在不同Dataset。相同文件SHA256已存在时，预览给出候选；确认导入必须明确existing或new。existing读取最近已有版本；new按该文件指纹递增版本。普通重复请求省略选择会返回错误。

Run输入复制自已保存Dataset。SQLite触发器禁止更新/删除快照，并禁止更新Dataset；API不提供输入改写或删除入口。Run无计算入口，仅保存未开始记录。

浏览器localStorage只保存上次Dataset ID；数据与Run从SQLite恢复。文件重传立即清除旧预览、选中行、筛选和当前Run，整本工作簿重新解析。

实际验收创建了多个合成数据集及SIM-27D预览数据集；夹具文件明确以synthetic命名，保留供复核。重复版本与旧失败记录均保留。API进程在同一数据库上实际重启，Chrome随后恢复合成数据集、Run和9,223票候选。证据见浏览器验收目录 `restart_layout.json`。

本目录数据库、血缘附件和验收截图为本地工作资产，未上传或发布。
