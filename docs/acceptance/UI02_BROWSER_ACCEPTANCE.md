# UI02 真实Chrome验收

## 2026-11-05 时间语义与事件标记小修

构建通过；真实Chrome专项10项检查通过，证据为`acceptance/UI02_POLISH_20261105_001732/results.json`。08:00:25显示计划完成/离场时间，08:00:51后显示实际仿真装车完成时间，08:01:01后显示实际仿真离场时间；回拨时恢复计划标签。

事件条按当日事件实际区间显示起止时刻，按可用宽度聚合全部事件。标记显示数量及分类色条，悬停/键盘聚焦显示时间范围、分类数量、对象明细，点击定位首个事件。57项完整计入，9,223票数据当天数量亦与完整事件账一致。保留按需生成的全部事件下拉框。

1920/1440布局通过，输入数据库哈希与原业务结果一致，无脚本错误。最新截图为同目录`final_polish_1440.png`和`event_tooltip_detail.png`；未改变业务事件或时间。

验收日期：2026-11-04—2026-11-05。结果：PASS。

浏览器为本机Google Chrome，Playwright `channel=chrome, headless=False`。截图均来自真实WebGL运行页面。

## 实际范围

- 完整交互：`acceptance/UI02_BROWSER_20261104_233936/results.json`，24项PASS。
- 最终优化回归：`acceptance/UI02_FINAL_20261104_235450/results.json`，8项PASS，脚本错误0。
- 后端重启：同目录`restart_result.json`，恢复Run `RUN-6fc2a100e1a6`、原游标及17件Placement。
- 网络禁用条件下原服务求解：同目录`adapter_network_guard.json`，17件Placement。

| 功能组 | 覆盖与证据 |
|---|---|
| 页面 | 正常窗口1920×1080、1440×900，无横向溢出，侧栏及全局栏保留 |
| 场景 | 仓库、货架/货位、叉车、货物、月台、车辆与道路实际渲染 |
| 输入 | 真实上传独立双表夹具，确认导入，创建Run，快照关联 |
| 动态 | 输入到场、虚拟卸货/上架/拣选、原17件装载、原规则仿真离场 |
| 交互 | 真正鼠标旋转、右键平移、滚轮缩放、拾取及悬停；对象定位；恢复视角、图层与全屏 |
| 时间 | 10倍速播放暂停、事件前后步进、拖动状态重建、当天事件定位、27天跨日范围 |
| 数据 | 不同Run结果分开，第一次输入快照保留，原源码哈希一致 |
| 恢复 | 页面重新打开、后端实际重启后恢复同Run及游标 |
| 第一页 | 原编号搜索正常，Dataset继续可选择 |
| 留白 | 第三至第六页主体为空 |

## 截图

完整流程目录`acceptance/UI02_BROWSER_20261104_233936/`：

| 文件 | 内容 |
|---|---|
| 02_cargo_arrival.png | 货物到场 |
| 03_forklift_move.png | 叉车搬运 |
| 04_stored.png | 虚拟上架 |
| 05_picking.png | 虚拟拣选 |
| 06_vehicle_arrival.png | 车辆到场 |
| 07_loading.png | 原Placement规划装载 |
| 08_departure.png | 原服务仿真离场 |
| 09_seek_reconstructed.png | 时间轴定位后状态 |
| 10_cargo_detail.png | 货物详情 |
| 11_vehicle_detail.png | 车辆详情 |
| 12_enterprise_27days.png | 企业货物27天范围 |

最终目录`acceptance/UI02_FINAL_20261104_235450/`：`final_full_1920.png`、`final_full_1440.png`、`enterprise_27day_final.png`、`restart_restored_1440.png`。前述完整流程截图反映首次功能验收，最终截图反映优化后正常窗口布局。

交付截图为同目录`delivery_overview_1920.png`、`delivery_overview_1440.png`，含最新区域标签与实际规划装载状态。`delivery_browser.json`记录最终进程重启后的无脚本错误检查。`forklift_interaction.json`及`forklift_detail_focus.png`记录真正点击叉车和双击聚焦，切换视角后时钟保持不变。

## 性能与修复记录

首次大数据12步拖动约7.98秒，未按流畅通过。定位到跨日切换反复创建当天上千条事件选项；改为按需生成，同时合并货架几何、按需渲染和大规模阴影降级。最终使用普通Chrome启动配置复测0.422秒。`performance_final_v3.json`另记录0.492秒。中间采样包含自动化窗口遮挡和热更新影响，保留为诊断记录。

最初Adapter写隔离检查把SQLite字节形式URI当普通路径拒绝；修复解码后原服务实际执行通过。最后切换Dataset时发现开发拾取缓存仍使用旧货物，已清空空状态缓存，专项回归脚本错误为0。

一次专项测试在异步Dataset加载完成前操作日期控件，修正为等待目标数据来源出现；另一次实际发现空状态异常并修复。未完成的`UI02_FINAL_20261104_*`目录保留已有截图，最终以235450批次结果为准。

全部验收使用本地独立数据与本地算法产物。企业候选的车辆缺失条件和计算预算见实施报告。
