# 双入口真实Chrome验收

结论：PASS。Chrome 159.0.8130.0，headless=False，1920×1080及1440×900；独立验收库，当前实际服务已恢复原库。

实际操作覆盖：两张卡片、未选择禁用、选中状态、草稿锁定、刷新恢复、返回查看、选择已有数据、Excel重复导入选择使用已有数据、配置与预检、冻结Run、显式启动授权、真实策略计算、17件装载、发车、页面刷新恢复、单车三维、运行档案、两分辨率无横向溢出、企业9223条完整保留并阻断。

最终记录：acceptance/DISPATCH_ENTRY_20261106_013127/browser_022655/browser_results.json，5组PASS、页面错误0。两条验收Run：S1=RUN-072228e0e9bc；COST_NATIVE=RUN-42e857e1d919。对应*_browser_evidence.json包含Run、模型、单车空间核验和档案投影。

截图位于同目录：01_strategy_1920、02_策略_preflight、03_策略_warehouse_1920、04_策略_loading、05_策略_archive、06_strategy_1440／1920、07_enterprise_blocked。

另在原业务库服务下打开新入口并验证Escape关闭；生成两份真实运行HTML报告并用Chrome打开，证据见验收根live_and_report_browser.json及*_report_chrome.png。

失败迭代与最终通过分开保存；不以单元测试或截图代替上述真实Chrome操作。后台重启前后旧验收运行仍可读取，实际业务库原Run与输入未被测试覆盖。
