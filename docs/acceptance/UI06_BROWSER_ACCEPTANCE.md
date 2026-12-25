# UI06 真实Chrome验收

2026-11-05 · SHOWCASE-UI06-FINAL · 独立本地模式。

主命令：`python -B tests/ui06_browser.py`。最终目录`acceptance/UI06_BROWSER_20261105_111603/`，结果PASS、页面脚本错误0。文件`results.json`保存逐项结果及四库哈希；`download_followup.json`覆盖最后的fetch/blob下载及错误提示。

## 覆盖结果

| 项目 | 实际验证 |
|---|---|
| 历史目录 | 3个真实Run全部展示；未开始原状态与规划/仓储结果分开 |
| 查询与筛选 | Run/订单/车辆、日期、状态、S1、合成来源及重置；真实多Run切换 |
| 运行详情 | 3单、3记录、17件、17位置、57事件、完成仿真0件；未知成本为空 |
| 车辆 | V0001的17条原装序及坐标、170kg/17m³；跳转UI05自动选车 |
| 事件 | 时间排序、车辆/订单联合筛选、原事件详情和UI03定位 |
| PDF | 实际下载综合与单车PDF；pypdf提取中文/编号，Chrome原生查看，综合8页 |
| Excel | 8表重新打开，订单000001为文本，17条装载、57条事件，缺运费为空；浏览器逐表读取生成文件 |
| CSV | 真实下载，文本编号、BOM、空值与公式注入保护；企业9223条、8条空运费 |
| 独立HTML | 复制到空目录、断网file://，旋转/缩放/平移/选中/播放/暂停/滑块通过；HTTP/HTTPS请求0 |
| ZIP | 实际下载，Run/Dataset一致，逐文件SHA校验，无密钥；不混其他Run |
| 本地数据 | 分类、字段查询、降序、完整记录、分页及关联入口；没有编辑、删除或SQL工具 |
| 企业空态 | 无车辆/装载结果；三维导出禁用，保留真实货物档案 |
| 状态兼容 | 显式HTTP夹具验证已停止/存在异常展示和筛选；未写入正式Run |
| 下载失败 | 显式HTTP失败夹具显示“文件已不可用，请重新导出”；实际CSV/ZIP传输复验通过 |
| 回归 | 六个导航和同一Run上下文、UI01–05聚焦路径正常；页面刷新恢复 |
| 只读 | 输入、仓储结果、事件索引、对话四库完整SHA一致；ro/query_only拒绝写入由临时单测验证 |

六页回归对既有UI02被动进度保存做传输拦截，不执行原写操作；档案查询和导出均使用实际后端。状态/传输失败夹具单独标注，没有计入真实业务事实。

## 截图与文件索引

以下均在最终验收目录，截图来自真实有界面Google Chrome。

| 内容 | 文件 |
|---|---|
| 总览/历史/两分辨率 | 01_archive_1440.png、17_final_archive_1920.png、18_final_archive_1440.png |
| 运行详情 | 02_run_details.png |
| 车辆档案 | 03_vehicle_archive.png |
| 事件档案 | 04_event_archive.png |
| 数据质量 | 05_quality.png |
| 报告导出 | 06_report_exports.png、14_report_history.png |
| 原生PDF/Excel读回 | 07_pdf_native.png、08_excel_readback.png |
| 断网三维 | 09_offline_full.png、10_offline_selected_top.png、offline_result.json |
| 业务数据/两尺寸 | 11_local_business_data.png、12_layout_1920.png、12_layout_1440.png |
| 企业无车辆 | 13_enterprise_no_vehicles.png |
| 状态与失败夹具 | 15_explicit_status_fixture.png、16_download_failure_fixture.png |
| 可独立使用文件 | V0001.html、运行报告.pdf、运行明细.xlsx、完整资料包.zip |

## 失败与修复记录

1. 初次离线构建残留Node的process引用，浏览器报`process is not defined`。离线Vite构建显式替换生产环境常量后通过；初版HTML保留在P0验收目录。
2. `UI06_BROWSER_20261105_111220`的Playwright字符串轮询被导出HTML严格CSP拒绝。改用原生控件断言和键盘操作，保留CSP约束。
3. `UI06_BROWSER_20261105_111338`恢复在报告中心时，脚本仍查找运行概览控件。脚本明确切换标签后通过；两个失败目录保留原结果与截图。
4. 最后增加规范化文件名唯一性及下载错误提示，重跑10项档案测试、构建，并以真实Chrome专项验证CSV/ZIP及显式失败提示，证据为download_followup.json。

测试：`python -B -m unittest discover -s tests -p 'test_*.py'`为44项通过；最后的档案专项10项通过。`npm run build`通过，含离线IIFE；共享Three.js块560kB提示保留。

未测试第二台物理电脑和企业46115事件的全量PDF打印；独立性验证采用单文件拷贝及断网/服务不可访问的浏览器环境，企业验证采用实际数据查询与CSV。没有重新调用调度或DeepSeek。
