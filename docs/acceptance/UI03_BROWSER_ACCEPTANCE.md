# UI03 浏览器验收

日期：2026-11-05。真实本机Google Chrome，`channel=chrome, headless=False`。

完整记录：`acceptance/UI03_BROWSER_20261105_005718/results.json`，29项PASS，脚本错误0。

## 覆盖

- 57条事件的ID、时刻、顺序与第二页逐项一致。
- 概览点击、六类编号搜索、前后空格、前导零、精确/部分匹配。
- 日期、秒级时间段、事件类型、来源、状态、专线联合AND查询。
- 正序/倒序，20/50/100分页，真实无异常空状态。
- 货物、车辆、虚拟仓储、装载和离场详情，任务及Placement来源。
- 货物、叉车、货架、车辆、装车及离场事件跳至第二页，原时刻、原Run、对象轮廓和目标时间轴标记正确。
- 浏览器前进/后退保留事件身份；返回恢复筛选、分页、选中事件和列表滚动位置。
- 企业9,223条到场、27天与四专线、46,115条事件后端分页；没有车辆或装车来源时为空。
- 错误Run/Dataset组合返回400；数据集切换无前一数据集残留。
- 第一页查询正常，第四至第六页主体留白。
- 1920×1080与1440×900页面及表格无横向滚动。
- 原输入快照、原回放payload与8票运费空值保持。

补验：`restart.json`记录后端实际重启后57条恢复、车辆跨页定位及返回筛选通过；`performance_readonly.json`记录索引查询约30—53ms，三份数据库文件查询前后SHA256相同。

## 截图索引

均在同一完整验收目录。

| 文件 | 内容 |
|---|---|
| 01_full_events_1920.png | 完整事件页 |
| 02_overview.png | 真实概览 |
| 03_cargo_arrival.png | 货物到场详情 |
| 04_vehicle_arrival.png | 车辆到场详情 |
| 05_virtual_warehouse.png | 叉车与虚拟任务 |
| 06_loading.png | Placement装载详情 |
| 07_departure.png | 仿真离场详情 |
| 08_no_recorded_exception.png | 真实无已记录异常 |
| 10_joint_query.png | 联合查询 |
| 11_link_cargo_arrival.png | 第二页货物聚焦 |
| 11_link_putaway.png | 第二页叉车聚焦 |
| 11_link_stored.png | 第二页货架聚焦 |
| 11_link_vehicle_arrival.png | 第二页车辆聚焦 |
| 11_link_load.png | 装载事件定位 |
| 11_link_departure.png | 离场事件定位 |
| 14_enterprise_27day_query.png | 企业27天查询 |
| 15_layout_1920.png / 15_layout_1440.png | 双分辨率布局 |
| 16_restart_restored_1440.png | 重启后恢复与筛选 |

失败记录`UI03_BROWSER_20261105_005640`保留：自动化输入datetime-local时零秒被浏览器规范化，引发Malformed value。改为等价分钟格式后继续验证秒级结束时间和查询边界，完整测试通过。
