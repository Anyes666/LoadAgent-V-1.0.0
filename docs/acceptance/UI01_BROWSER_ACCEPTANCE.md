# UI01 真实浏览器验收

## 产品打磨专项

`acceptance/POLISH_20261104_225219/results.json`：真实可见Chrome专项10项检查通过，覆盖搜索入口唯一、三编号占位文字、阶段标识移除、两侧筛选联动、重置同步、两个分辨率、演示/企业来源标签、其余五页留白及数据库文件哈希保持一致。

最新截图：同目录 `demo_1920.png`、`demo_1440.png`、`enterprise_1440.png`。构建通过，后端测试5项通过，其中新增检查确认仅改变文件名不会获得企业来源身份。

## 首轮完整验收

日期：2026-11-04。最终结果：PASS。浏览器：已安装Google Chrome，Playwright `channel=chrome, headless=False`，真实页面操作。

完整验收记录：`acceptance/RUN_20261104_224126/results.json`（27项PASS、页面脚本错误0）；重启及最终布局补验：同目录 `restart_layout.json`。

| 范围 | 结果 |
|---|---|
| 1920×1080、1440×900，六导航与顶部栏 | PASS |
| 五个未开发页面主体留白 | PASS |
| 模板真实下载、双Sheet上传与统计 | PASS |
| 货物详情、车辆详情、异常原因 | PASS |
| 订单号、货物ID、运单号、精确与部分匹配 | PASS |
| 前后空格、编号前导零、省份、联合查询 | PASS |
| 无结果、清除选中、重置、分页回第一页 | PASS |
| 数据集A/B相同订单号隔离 | PASS |
| 重复文件选择existing/new | PASS |
| 刷新、关闭上下文重开、API重启恢复 | PASS |
| 未开始Run、独立输入快照 | PASS |
| 企业候选9,223票、四专线、8票运费null | PASS |
| 全部synthetic尺寸、逐票原始入库时间一致 | PASS |
| 无车辆预览模式，Run按钮禁用 | PASS |

双Sheet夹具为合成测试数据：3条货物、1辆车、17件、170kg、17m³。企业候选作为独立货物单表验收。

## 截图索引

目录：`acceptance/RUN_20261104_224126/screenshots/`。

| 文件 | 内容 |
|---|---|
| 01_full_plan.png | 完整计划导入 |
| 02_dual_sheet.png | 双Sheet识别 |
| 03_cargo_table.png | 货物明细 |
| 04_vehicle_table.png | 车辆明细 |
| 05_data_issues.png | 异常 |
| 06_order_detail.png | 订单详情 |
| 07_order_search.png | 编号搜索 |
| 08_province.png | 省份筛选 |
| 09_combined.png | 联合查询 |
| 10_dataset_restore.png | 数据集恢复 |
| 11_blank_page.png | 未开发页面留白 |
| 13_enterprise_9223.png | 企业候选9,223票 |
| 14_enterprise_lineage.png | 企业时间血缘与模拟尺寸 |
| 15_final_layout_1920.png | 最终1920布局 |
| 15_final_layout_1440.png | 最终1440布局 |
| 16_enterprise_restored.png | 重启恢复企业数据 |

所有截图来自实际运行的Chrome。最终布局补验同时检查无页面横向溢出、分页在视口内、详情独立滚动。

首轮 `RUN_20261104_224014` 在企业时间断言中额外拼接时区，测试失败；修正断言后重跑通过。失败记录保留。最终验收脚本与补验脚本在tests内，测试失败未改写为成功。
