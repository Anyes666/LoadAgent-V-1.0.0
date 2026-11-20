# S1／COST 双入口实施交付报告

任务：DISPATCH-STRATEGY-ENTRY-001。日期：2026-11-06。结论：**PASS（受支持合成计划的独立单策略运行）**。

入口：http://127.0.0.1:8611 。点击“新建调度运行”，先选策略，再选或导入数据，配置与预检，冻结Run，最后明确授权开始。

## 1．实际修改内容

新增：
- `dispatch_config.py`
- `dispatch_service.py`
- `dispatch_read.py`
- `dispatch_worker.py`
- `dispatch_trace.py`
- `cost_runner.py`
- `src/DispatchWizard.tsx`
- `src/dispatch.css`
- `tests/test_dispatch_entry.py`
- `tests/dispatch_browser.py`
- `tests/fixtures/dispatch_synthetic_17.json`
- `tests/fixtures/dispatch_synthetic_17.xlsx`

修改：
- `adapter.py`
- `adapter_worker.py`
- `analysis_service.py`
- `archive_service.py`
- `backend.py`
- `warehouse_api.py`
- `src/main.tsx`
- `src/WarehousePage.tsx`
- `tests/test_warehouse.py`

`dist`及`assets/offline`由现有构建命令重新生成；没有依赖变更。M0审计、接口契约、浏览器验收、变更记录见同前缀文档。

## 2．架构变化

前端新增两个策略卡片及服务器草稿，选择后锁定策略；刷新可恢复。原计划导入及六导航保留。两种策略复用同一解析基础设施。

后端用dispatch_draft、dispatch_binding、dispatch_job三个新增表承载草稿、不可变身份和有效执行状态。旧run表、历史行和不可变快照触发器保留。Run、快照、身份绑定同事务创建。重复启动返回同一job_id。

计算状态与回放状态分开；后台单计算槽独立排队。每个Run持有独立子进程目录，COST复用原InventoryStore，订单、预约、账本不跨Run共享。启动后原生建议由启动授权接受，不静默回退策略。

## 3．S1验收结果

验收Run：`RUN-072228e0e9bc`（独立验收数据库）。

实际路径：CalendarRuntime → InteractiveSession(S1, block_space) → DispatchEngine → 原BlockSpace。

入口计数：{"S1_SESSION": 1, "S1_CANDIDATES": 1}。COST入口未调用。合成3订单／3记录／17件全部生成17个空间Placement并完成仿真离场。单车装载服务模式为spatial，刷新恢复通过。

## 4．COST验收结果

验收Run：`RUN-42e857e1d919`（独立验收数据库）。

实际路径：InventoryApplication.cost_loop → inventory_cost_runtime → RollingDispatchAdvisor → cost_arrangements → InventoryApplication.verify_manifest → 原BlockSpace。

入口计数：{"COST_ARRANGEMENTS": 7, "INVENTORY_GEOMETRY": 49}。S1入口未调用。合成3订单／17件完成，保存7次建议与复核，17个Placement，仿真离场及刷新恢复通过；受控合成预设的新增车次责任费用为900元。

首版准入：完整Run最多6订单／6车辆、单专线；不拆集合。默认256候选、10000状态、20秒，几何调用预算10秒；原生硬上限6／6／512／30000／60秒不变。初始队列按实际转换事件数量检查512条限制，执行反馈检查256条限制。COST配置需完整费用、期限、就绪、质量包装确认、拼单权限、车辆窗口和资源日历。缺项逐项阻断。

企业9223条候选在Chrome中完整保留并显示阻断，未启动计算。需要返场周转或超过上述范围的业务输入保持BLOCKED，后续需单独授权能力扩展。

## 5．测试结果

| 检查 | 实际结果 |
|---|---|
| `python -B -m unittest discover -s tests -p 'test_*.py' -v` | 52通过，0失败，0跳过；最终日志unittest_final.log |
| 原工程聚焦integration测试：cost_decision、continuous_cost_loop、cost_geometry_routing、cost_search_budget、cost_pooling_acceptance | 84通过，0失败；8项按integration标记筛除，未计入通过 |
| `npm run build` | TypeScript检查、Vite及offline构建通过；现有Three.js分块超过500KB提示保留 |
| Python构建检查 | 根目录20个Python模块编译通过，字节码全部写入本次验收目录 |
| `python -B tests/dispatch_browser.py` | 安装的真实Chrome 159.0.8130.0，1920×1080及1440×900，5组验收通过，页面错误0 |
| 只读旧档案及持久化 | 11张原有受保护表逻辑内容哈希不变 |
| 写入范围探针 | S1、COST均阻止对原算法源码根的越界写入 |
| 发布动作 | 未执行Git提交、推送或外部发布 |

原工程pytest命令显式指定本次验收目录为cache_dir及basetemp，未使用默认全套pytest表示全部测试。network／llm／manual等范围未执行；本轮没有改模型接入或外部服务。

较早迭代发现并解决：草稿刷新恢复、异步绑定覆盖确认框、UTF-8输入、原生尺寸来源枚举转换、旧状态夹具兼容；另修正浏览器测试的base_url及企业来源枚举。原生失败日志保留cost_native_01.log、cost_native_02.log；浏览器分轮记录保留browser_022114和browser_022655。最终结果以最后一轮为准。

## 6．数据与兼容性

原业务库恢复为runtime/showcase.sqlite3及warehouse.sqlite3，原3条Run仍为原记录，实际库没有导入验收Run。只新增调度元数据表；测试运行留在acceptance目录。

11张旧表（包括输入、原Run、快照、已保存模型）逻辑哈希与基线一致；动态回放游标另作运行进度，不作为冻结输入。4个原核心文件指纹复核一致。两个原工程Git工作区已跟踪改动数量仍分别为1379和87，未修改它们的源码。

UI03—UI06仅补充策略／状态／费用读取，原报告、导出及查询组件复用。旧无策略身份记录保持未记录；已有结果明确保存S1时按证据展示，不回填历史库。依旧依赖原工程源码及本机Python环境，未复制算法实现。

## 7．遗留问题

- 已解决：双入口、真实调用隔离、不可变输入与策略身份、等待复核、费用结果及原记录兼容。
- BLOCKED：超出首版COST能力或契约资料不足的输入，包括当前企业9223条候选。
- 未验证：企业正常车队规模、物理返场、多月台全局优化及大规模性能；这些不在本任务范围。
- 前端没有独立组件测试脚本，采用现有TypeScript构建及真实Chrome端到端测试。

## 8．最终结论

S1入口PASS；COST_NATIVE入口PASS；受支持输入下的双入口功能交付PASS。企业全量调度准入仍为BLOCKED，页面有明确原因。

真实浏览器证据：`acceptance/DISPATCH_ENTRY_20261106_013127/browser_022655/`。在线实际库页面复核与报告浏览证据：LIVE_strategy_1440.png、live_and_report_browser.json、S1_report_chrome.png、COST_NATIVE_report_chrome.png。

本轮完成后停止，未增加对照实验、第三策略、车辆生命周期或新的算法。
