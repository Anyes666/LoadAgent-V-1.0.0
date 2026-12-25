# LoadAgent 的 AI Agent 决策边界与首轮研究建议

2026-12-01 · 独立评审 · GPT-6.2 Sol XHigh

## 研究决策

**优先建设带证据的异常诊断与方案验证，保留确定性调度。** 工作台已有真实模型调用代码，也已有与配载、调度及独立复核分离的业务链。最值得投的第一笔工作是修补证据查询、把业务事实绑定到具体对象和时刻、让每个候选可以独立复验。随后检验单 Agent 能否减少人工澄清和定位异常的时间。直接由大语言模型（LLM）生成调度动作仅作为隔离基线。多 Agent 方案需要在同预算下优于共享求解器、仿真器和验证器的单 Agent。

**FACT** · 本轮运行 38 项现有测试及 51 个子测试，全部通过。另做了三项隔离探针，复现了未经事实验证的流式回答顺利结束、同一组数值在两辆车间错配、证据查询翻页漏项。前两项是注入受控模拟响应后走通的程序路径，实际模型的出现频率未知。第三项使用真实事件索引和合成记录。

工作台 `main` 的源码身份为 `27514a7a7a5cbbc7c8b0fccf69d987eaaad1c27f`。涉及启动、分析、证据、解释和对应测试的文件与该提交一致。核验使用临时库、测试夹具和模拟模型响应。本轮无在线模型请求、真实货物评测、现场验证或 A/B/C/D 性能试验。

## 1. 现有入口与实现

| 工作台路径 | 实际代码与边界 | 失败和证据行为 |
|---|---|---|
| 日常任务管理 → 新建任务 | 启动脚本进入 `launch.py`，后端 `/api/competition/start` 运行 `Competition.start/calculate`。默认 `S1_BATCH_V2`、`ECONOMIC_20H_V1`、`UNLIMITED_SOCIAL`。计算、独立复核均为本地子进程，检查状态为 `PASS` 才投影出待保存结果。通用调度另有 `DispatchService.start` 和输入放行。 | 分析工具用于读取已存结果，白名单中没有计算、发车、叫车或保存生产方案的能力。调度、校验与对话落库分属不同调用链。 |
| 装载分析 → 业务问答 | `AnalysisPage` 走 `/api/analysis/chat`，`AgentService.chat` 通过服务端事件流（SSE）调用外部模型；后端重组函数参数，执行当前运行的 13 项只读工具。首轮带 `tool_choice=required`，最多 5 次模型请求、12 次实际工具调用，每次流有独立超时。 | 错误脱敏，支持停止，退出与会话持久化可检查。工具返回的真实事件编号可定位，但文本在核验前即可流出，最终也未逐项检查证据。模型连接失败时该对话报错，确定性仪表盘仍可单独查询。 |
| 经营概览 → 智能经营解读 | `ReplayInsight` 走 `/api/analysis/insight`，`brief` 预计算汇总、同口径对比或单车数据，`generate` 发送 brief 给模型。比较先核对输入、时间、策略、场景、资源等已保存字段。 | 无配置或错误时提示，档案摘要仍可读。生成只检查非空与正常结束，附带的至多两个决策事件由程序选出，未核验正文每项陈述。 |
| 仓储回放、车辆装载、经营讲解 | `RunGuide.answer` 先用 `context/reply` 与模板生成事实及引用，再用 `edit_copy` 可选润色。钟点页只从 `event.at <= at` 的记录挑证据，车辆引用绑定车次；已有相应原生标记时，`decision_detail` 匹配决策编号、原生编号、时间、动作、订单以及准入状态。 | 原稿、数字和单位、关键限定语等有程序检查，再由同配置模型作语义复审。拒绝、异常或发现事实名词范围变化时回退本地原稿。报表可先读本地原稿并按需润色。已知旧档案通过预设哈希校验证据源；缺失匹配时留空。 |

路径依据。 [启动](../../../launch.py#L116) · [后端入口](../../../backend.py#L399) · [比赛任务](../../../workbench/competition/service.py#L74) · [通用调度](../../../dispatch_service.py#L136) · [流式模型服务](../../../deepseek_agent.py#L138) · [经营解读](../../../replay_insights.py#L91) · [业务讲解](../../../run_explanation.py#L629) · [策略原生证据](../../../workbench/competition/decision_evidence.py#L30)。

**FACT · 权限与数据流。** 后端默认监听回环地址，POST 有浏览器来源检查。会话按数据集与运行绑定，SQL 或文件读取不属于工具集合。工具服务依赖业务入口校验运行归属及状态。当前源码显示的身份边界止于本机服务与数据作用域，未见用于多用户的角色授权。模型请求默认走配置的 DeepSeek 兼容地址，配置值可改变目标；工具出参包含文件名、订单、运单、费用等字段，历史对话与工具结果写入独立的 Agent SQLite 库。报表发送的是摘要或模板底稿，仍含实际数值、事件理由或用户问题。网络权限、字段脱敏和本地留存需要分别管控。 [工具字段与白名单](../../../analysis_service.py#L188) · [发送与会话持久化](../../../deepseek_agent.py#L36) · [来源检查](../../../backend.py#L399) · [监听地址](../../../backend.py#L492)。

**FACT · 同源备查。** 课程设计工程通过原配载规则、装序与工程排程建立训练情景，重量和车辆能力有课程占位值。LogisticsLab 的答疑网关目前调用 `mockProvider`，教学契约同时有本地证据模板。课程数据可作为明确标注的压力案例，教学代码可作离线答疑合同示例。两者分别用作课程仿真与训练参考；它们的输出不足以估计当前工作台在线服务性能。 课程工程说明（外部项目） · 课程协同代码（外部项目） · 训练网关（外部项目） · 教学答疑契约（外部项目）。

## 2. 已复现缺口与投入顺序

| 编号 | 核验结果 | 研究决策 |
|---|---|---|
| P1 流式依据 | 模拟供应商正常结束、零工具调用并返回一条虚构费用和事件编号。程序仍发出正文并保存为 `complete`，记录零有效引用。前端代码只给与证据列表匹配的编号加链接，未知编号会留作普通文本。现有流恢复用例也接受无工具的正常结束。 | 先用服务端证据闸门约束「成功」。把输出绑定到本次有效查询或明确的未知状态。用户可见的可核验正文经过结构化验证后提交。连接失败时给出当前运行的程序化摘要或明确降级状态，记录原因。 |
| P2 语义错配 | 原稿「A车等了 2 分钟，B车等了 12 分钟」与两车数值互换后的文本有相同的词元多重集。模拟语义复审错误返回 `equivalent: true` 时，`edit_copy` 接受错配文本。两个模型步骤复用了配置，尚未测其联合误判率。 | 先把事实锁在 `实体 ID × 指标 × 时间窗 × 单位/分母 × 已观察/推断/未知 × 证据`，再将模型限制为排序、模板选择和经验证的短叙述。用同数字换车/换票、推断变事实、等待起止交换、百分比改百分点建立测试。 |
| P3 检索漏项 | 25 个有序合成事件中，请求 `size=5`，第 1 页得 1–5，第 2 页得 21–25。索引按 20 条计算偏移，外层每页取前五条。范围内的证据在进入模型前就被漏掉。 | 先验证检索完整性、引用属于当前查询的行、跨页边界以及空查询含义。明确区分「没有事件」和「当前页没有事件」。 |

来源。 [流完成判定](../../../deepseek_agent.py#L161) · [前端证据渲染](../../../src/AnalysisPage.tsx#L48) · 无工具的流恢复测试（历史引用 `tests/test_analysis.py`） · [编辑的事实检查](../../../run_explanation.py#L78) · [工具分页](../../../analysis_service.py#L214) · [底层偏移量](../../../event_index.py#L147)。

**INFERENCE · 比添加 LLM 更值得投入的任务。**

1. 建立决策时刻可重建的证据快照。冻结可见订单、事前车辆和月台状态、规则版本、报价与预测来源、原生候选和检查结果。钟点讲解已有事件时间截断可复用。通用问答工具只暴露对象和分页参数，按完整档案查；它用于事后问答，不能直接当作事前仿真代理的观察接口。[回放时刻](../../../run_explanation.py#L475) · [归属与历史证据](../../../workbench/competition/decision_evidence.py#L82)。
2. 扩大确定性输出与验证覆盖。校准每个指标是按票、件、装载单元还是车次，并注明预测、策略决定、仿真执行或企业输入的来源。对装完或发车的陈述引用对应执行事件，对「为什么」引用相同订单与时间的策略日志。求解器返回可行解只证实模型约束，作业放行还要验证卸装通道、装载安全、整票归属和资源时序。现有独立复核是优先复用的起点，候选动作的复核覆盖仍需逐项清点。 [原生证据匹配](../../../workbench/competition/decision_evidence.py#L30) · [结果独立复核](../../../warehouse_execution/competition_docks/independent_check.py#L350)。
3. 将自然语言价值集中到异常归类、意图澄清和跨角色解释。结构化订单导入、单位换算、合计数、固定放行规则以及几何计算由程序执行。单 Agent 最先试验「这票为什么仍在等」「车没来怎样比较后续方案」「临时禁用某月台从何时生效」等上下文问句。现有历史档案只支持已观察与已记录的解释。替代方案代价来自新的、参数冻结过的离散事件仿真。 [本地意图与证据](../../../run_explanation.py#L220) · [当前工具对可替代方案的边界](../../../analysis_service.py#L221)。

## 3. 一手研究与可迁移边界

| 原始研究与代码 | 已发表或原文报告的结果 | 可迁移的做法与边界 |
|---|---|---|
| Ramamonjison 等，*NL4Opt Competition: Formulating Optimization Problems Based on Their Natural Language Descriptions*，NeurIPS 2022 Competition Track，PMLR 卷 220。 [论文](https://proceedings.mlr.press/v220/ramamonjison23a.html) · [全文](https://arxiv.org/html/2303.08233) · [数据与代码](https://github.com/nl4opt/nl4opt-competition) | 单独评实体识别与规范化约束表述。论文报告最佳实体 F1 为 0.939，生成任务最优分数为 0.899，后者按规范化声明误差计分。 | 先评从中文问句抽取到中间约束的语义，再评动作。原数据是结构较清楚的线性规划题，动态资源、装载几何和口语多义性需独立数据。 |
| Ahmaditeshnizi、Gao、Udell，*OptiMUS: Scalable Optimization Modeling with (MI)LP Solvers and Large Language Models*，ICML 2024。 [会议论文](https://proceedings.mlr.press/v235/ahmaditeshnizi24a.html) · [全文 §3–4](https://arxiv.org/html/2402.10172) | 经理、建模、编程、求解校验分工；GPT‑4 的 OptiMUS 在论文三题集报告 78.8%、66.7%、72.0%，均高于标准提示。 | 可借鉴约束依赖图与错误反馈。题集验证数学模型及解值，未测本地时效、动态几何和权限。运行时保留已实现的求解接口及受限参数契约。 |
| Kambhampati 等，*LLMs Can’t Plan, But Can Help Planning in LLM-Modulo Frameworks*，ICML 2024。 [会议论文](https://proceedings.mlr.press/v235/kambhampati24a.html) · [全文 §3–4](https://arxiv.org/html/2402.01817) | 外部 VAL 验证加回馈的案例中，原文报告标准 Logistics 规划任务成功率约 70%，符号混淆积木场景约 10%。 | 让外部程序裁定可行性，把有限反馈交回提案者。原文的 Logistics 是符号规划基准，实仓与业务校验要靠本项目可观测条件。 |
| Yao、Shinn、Razavi、Narasimhan，*τ-bench*，ICLR 2025。 [会议论文](https://proceedings.iclr.cc/paper_files/paper/2025/file/1b126cc38b8638e07bef37e7b2bb72bf-Paper-Conference.pdf) · [全文 §4–5](https://arxiv.org/html/2406.12045) · [代码](https://github.com/sierra-research/tau-bench) | 用最终状态和规则验收客服任务。论文零售示例中，同一模型单次通过大于 60%，八次全通过低于 25%。 | 用任务成功与重试稳定性共同计分。零售和航空结果只提供指标设计参考。 |
| Cemri 等，*Why Do Multi-Agent LLM Systems Fail?*，NeurIPS 2025。Kim 等，*Towards a Science of Scaling Agent Systems*，arXiv v3，2026。 [Cemri 等全文](https://arxiv.org/html/2503.13657v3) · [故障分类代码](https://github.com/multi-agent-systems-failure-taxonomy/MAST) · [Kim 等全文](https://arxiv.org/html/2512.08296v3) | 前者基于七个框架的 1,600 余条轨迹归纳 14 类故障。后者在六类基准测试时控制工具和计算预算，报告收益对任务结构敏感，其中顺序规划场景下降。 | 记录角色错配、遗漏、重复、提前结束和错误传播。多 Agent 试验以并行可拆的异常类型为先。原文顺序规划以游戏制作任务为例，效应大小不用于本项目预测。 |
| Debenedetti 等，*AgentDojo*，NeurIPS 2024。 [会议论文](https://proceedings.neurips.cc/paper_files/paper/2024/hash/97091a5177d8dc64b1da8bf3e1f6fb54-Abstract-Datasets_and_Benchmarks_Track.html) · [全文 §3–4](https://arxiv.org/html/2406.13352) · [代码](https://github.com/ethz-spylab/agentdojo) | 以可重复环境检查工具读取非可信数据时的行为，报告 97 个常规任务和 629 个安全测试用例。 | 把业务备注、文件名和工具结果当数据，由应用层决定字段能否出域、工具能否使用和结果能否发布。项目本轮只检查本机、合成环境中的行为。 |

## 4. 受限 Agent 方案

自然语言输入依次经过「冻结当前状态 → 提取意图 → 消歧/校验 → 生成候选 → 仿真执行 → 独立复核 → 渲染证据」。输入里的「某线今天晚班暂时只有一座月台，哪个方案最少延误」应转成带作用域、时区、生效区间和证据的情景假设；实际资源变更由具备授权的操作入口处理。

- **意图契约。** 使用有版本的 JSON 模式定义允许值。各字段带 `subject_ids/action/effective_interval/constraint/relation/value/unit/source_ref`。显式区分用户偏好、研究假设、现行业务规则、已观察事件。模型输出类型正确后，仍需验证对象归属、单位、时区、约束强弱、可组合性以及授权。遇到「晚点」「发走」有多义时允许追问、列举受影响方案或退出。拒绝让文本中的值覆盖真实状态。
- **工具契约。** 从当前已有只读证据、候选求解、独立复核抽取可复用接口，先在隔离环境内接固定状态快照。求解器生成和评分，仿真在同一未来情景种子下复验。候选含输入哈希、策略版本、资源状态版本、时间证书、几何复核摘要和候选失效条件。时间或资源变化后重新验证；模型返回文本本身不构成执行令牌。
- **失败与恢复。** 限制端到端截止时间、模型调用、求解节点与仿真次数；超时回到冻结的确定性基线或给出需澄清状态。复核工具明确返回 `pass / fail / unknown` 和原因码；未知不等同通过。完全可核验的建议和确定性错误由程序模板渲染，标注模型建议有效性的范围。幂等键绑定运行、快照与候选哈希。
- **D 的最小分工。** 意图角色绑定解析与澄清，候选角色调用固定的优化与仿真工具，诊断角色只报告相互冲突的证据、约束和可复核反例。共享不可变快照，互传结构化工件与引用，程序协调器统一派发预算、合并与终止。分歧保留多个经校验的候选或升级人工确认；放行由确定性复核与带权限的操作入口决定。C 可以在同一进程完成相同步骤并调用同一验证器，测试分工本身的增益。

## 5. 四组对照与可证伪实验

### 5.1 组别与同信息比较

| 组别 | 每次决策交付 | 对比价值 |
|---|---|---|
| A 确定性 | A0 使用现行规则和已实现求解器，与现行入口一致；A1 用字典、规则解析器或结构化表单处理口语要求，再使用同候选搜索接口和仿真。另以专家标注的精确意图 + 同求解器量化意图提取损失。 | A0 测上线基准，A1 是自然语言任务的主要对照。专家意图仅作为上限诊断。 |
| B 直接 LLM | 提供与其他组相同的决策快照、现行规则和只读资料。LLM 给出动作、适用条件和证据，可以澄清或放弃；方案直接进入相同的离线验证与评分器，生成阶段无优化器代选或仿真反馈。 | 检验端到端直接决策、效率以及可行性，分别记录隔离候选被拒与后续安全回退。 |
| C 单 Agent + 求解器 | 单 Agent 解析、填充类型化约束、调用既有求解器，使用同一受限仿真与复核反馈修订或退出，协调器决定怎样返回结果。 | 测一份模型上下文在混合流程的收益。仅允许一次求解的 C0 和打开反馈的 C1 可分辨反馈收益。 |
| D 多 Agent + 求解器/仿真 | 两至三个角色通过相同的结构化工具和中间结果合作；最后复用 C 的确定性校验器。 | 主要比较 D 与 C1，衡量角色拆分。再用 C1 的同预算多次提案控制采样次数。 |

- **观察一致。** 同一决策时刻可见的输入、当前资源、规则版本、报价、预测生成时间和证据全组一致。候选窗口和动作空间固定，独立验收仿真种子与未来真实订单对提案端隐藏。组别定义的差异是求解器和反馈的使用方式。另运行一次所有组共享固定候选菜单、只做选择的对照，测自然语言判断；C/D 主要比较中两组可选工具及反馈完全一致。
- **预算一致。** 主实验固定端到端截止、CPU 核数、内存、总候选调用数、单候选节点和总仿真次数。B/C/D 的模型版本、温度及总输入输出词元预算一致，D 的角色通信和重试计入。A 也遵守端到端限制，可支配同一计算资源或提早结束。补预算敏感性曲线，区分等时延、等模型预算和实测单位有效建议成本。首轮每个决策可从「最多 4 个候选、每候选 3 个共同探索种子、另 8 个评分种子」小规模预试，调好后冻结留出参数；这些数量是拟议配额。
- **数据与标注。** 首轮拟构建 24 个基础任务，各 3 种问法，覆盖典型、缺字段、冲突时间、接近门槛、车型或月台不足、超重/不稳、线路相似名称以及互换两个对象数字。先以 8 个工作案例定稿，16 个基础场景整体留出，近同日、同线路、改写和重复种子不跨集合。两位具有业务背景的标注者独立给出语义槽位、可接受动作集合、需要澄清的缺项和不可接受动作；意见分歧仲裁并保留证据。同一语义的同义改写聚合到同一簇。模型可用时每个提示至少 5 次重复，随机运行顺序，使用同场景与共同环境种子；报告运行时批次、提示版本和温度。
- **从小到大。** 第一阶段用 1–2 辆车、1–2 个作业资源、少量合成订单和手推/穷举真值验证检查器。第二阶段加入合成航线与有权限的冻结回放，分别处理延期、拒单、拆票风险等，保留可追溯基线。真实货物与企业现场数据另按授权及预案处理。样例和既有档案适合验证行为，评估真实运营收益需要校准后的运行状态和独立证据。

### 5.2 两层主指标和停止条件

1. **语义正确。** 验收关键槽位精确匹配与语义全对率，分业务来源、实体、单位、阈值/比较符、时间、硬/软约束、是否需要澄清。允许经人工验收的多个等价中间表达。编辑文本用主张级别检查实体到数值的映射、时点和依据；证据链接存在、证据支持陈述、覆盖关键结论分别计数。首个适配任务测异常定位与给出可执行补充信息，盲审正确性并测调度员的完成时间。
2. **动作可执行与实际回放表现。** 原始候选、独立复核后的候选和回退后的最终动作各给一份分数。检查任意一项硬约束失败、证据无法复现、状态已过期及动作未完成。对正确的澄清或无解标记，按金标准给分且计入覆盖率分母，不充作有效发运方案。只对同可行层级、同结束窗的方案比较物流总成本、准时发运、积压、最长等待和尾部时延；额外报告将所有失败、超时、回退计入的全案合成指标。
3. **代价与稳定性。** 分开报告真实拒绝率、应答覆盖率、原始和最终的关键错误率、证据缺失、回复首屏时延和最后一个可信结果的第 50/95 百分位、调用词元、CPU 时间、复核次数。人为设定「发现错误到纠正所需调度员工时」和「假建议后果」两档假设，做灵敏度分析；推理费用、仿真物流费用和人工时间各报原单位。按任务簇配对引导法给区间，连续日块保留相关性；重复模型运行用按任务估计的 `pass^3`（随机取三次全通过的概率），同一案例变体不增有效场景数。D 的角色交接错误单独计数。
4. **拟议闸门。** 检查用例必须拦住所有构造的高风险候选且业务写入为零；报告总体错误率上界。即使 16 个独立留出场景观察到零错误，单侧 95% 二项上界约 17%，只够决定是否继续试验。C 相较 A1 在留出集关键语义与安全门通过率端到端提升至少 10 个百分点、配对置信区间下界大于零、人工处理时间下降，才进入更大评测。D 相较 C1 同预算在预先指定的可拆分场景需要至少 5 个百分点的端到端收益，区间下界大于零，关键错漏零新增，第 95 百分位总时延不得多于 20%；达不到就继续采用 C 或 A。数值是研究初筛建议，正式试验在查看留出标签前锁定阈值。

**可证伪假设。** H1 假设结构化意图与程序复核能降低数值与实体错配、时间窗错配及错误发运建议，同时保持有效覆盖。H2 假设 C 的收益主要来自语言预处理。如果专家结构化输入与规则解析已覆盖目标，或 C 相较 A1 未缩短人工处理时间，增投模型调用的依据不足。H3 假设 D 的增益出现在可并行排查的异常中。若单 Agent 在相同工具和采样次数下也达到该收益，应将收益归于共同因素并继续定位原因。

**下一步研究顺序。** 先用 A1、金标准和模拟响应建立可复验语义与动作检查，从仓储回放和只读异常问答切入。若尚无可用本地模型，用模拟响应只验证流程、失败和权限；在线效应与费率需待授权且完成版本冻结。本轮交付的是代码审计、三个隔离复现与预注册建议。

## 附录 · 最小复现

工作台根目录运行，已记录环境为 Windows PowerShell、Python 3.10.11、pytest 9.1.1。探针使用 `tests/test_analysis.py` 的已有合成夹具。现有套件结果为 `38 passed, 51 subtests passed in 9.16s`。

```powershell
python -B -m pytest -q -p no:cacheprovider tests/test_analysis.py tests/test_replay_insights.py tests/test_run_explanation.py
```

三项探针在同一 PowerShell 命令中运行。模型端输出均由模拟响应提供；排序事件写入夹具的临时数据库。

```powershell
@'
import json
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from analysis_service import run_tool
from deepseek_agent import AgentService
from run_explanation import edit_copy, tokens
from test_analysis import AnalysisTests

def stream(choice):
    return BytesIO(('data: '+json.dumps({'choices':[choice]}, ensure_ascii=False)+'\n').encode())

case=AnalysisTests()
case.setUp()
try:
    dataset,key=case.scope
    agent=AgentService(case.a,Path(case.tmp.name)/'probe.sqlite3')
    body={'dataset_id':dataset,'key':key,'question':'这个运行保存了历史运费吗？'}
    fixture_answer='已保存 993 元历史运费。[E9999999]'
    emitted=[]
    with patch('deepseek_agent.request',return_value=stream({'delta':{'content':fixture_answer},'finish_reason':'stop'})) as outbound:
        agent.chat(body,lambda e:emitted.append(e) or True)
    history=agent.store.history(dataset,key)['messages'][-1]
    with agent.store.db() as db:
        tool_rows=db.execute('select count(*) from tool_call').fetchone()[0]
    print(json.dumps({'case':'SSE unverified final','provider_tool_choice':outbound.call_args.args[0]['tool_choice'],'tool_calls':tool_rows,'delta_shown':any(e.get('text')==fixture_answer for e in emitted),'stored_state':history['state'],'citations_attached':len(history['evidence']),'invented_claim_stored':history['content']==fixture_answer},ensure_ascii=False))
finally:
    case.tearDown()

base='A车等了 2 分钟，B车等了 12 分钟。'
edited='A车等了 12 分钟，B车等了 2 分钟。'
reviewer_answers=iter([{'text':edited},{'equivalent':True}])
result,state=edit_copy([[base]],'两车各等多久？','经营分析',model_call=lambda *_:next(reviewer_answers))
print(json.dumps({'case':'reassigned numeric facts','multiset_equal':tokens(edited)==tokens(base),'accepted_with_false_positive_reviewer':state=='edited' and result==edited},ensure_ascii=False))


case=AnalysisTests()
case.setUp()
try:
    dataset,key=case.scope
    with case.ws.db() as db:
        row=db.execute('SELECT payload FROM simulation WHERE key=?',(key,)).fetchone()
        model=json.loads(row[0])
        model['events']=[{'id':f'E{i:07d}','at':model['start']+i,'kind':'CARGO_ARRIVAL','source_kind':'INPUT_PLAN','cargo_id':'C0001'} for i in range(1,26)]
        db.execute('UPDATE simulation SET payload=? WHERE key=?',(json.dumps(model),key))
    case.index.refresh(key)
    pages=[[int(row['event_id'][1:]) for row in run_tool(case.a,'query_events',{'size':5,'page':page},dataset,key)['data']['items']] for page in (1,2)]
    print(json.dumps({'case':'query_events pagination','expected_pages':[[1,2,3,4,5],[6,7,8,9,10]],'actual_pages':pages}))
finally:
    case.tearDown()
'@ | python -B -X utf8 -c "import sys; sys.path.insert(0,'tests'); exec(sys.stdin.read())"
```

```json
{"case":"SSE unverified final","provider_tool_choice":"required","tool_calls":0,"delta_shown":true,"stored_state":"complete","citations_attached":0,"invented_claim_stored":true}
{"case":"reassigned numeric facts","multiset_equal":true,"accepted_with_false_positive_reviewer":true}
{"case":"query_events pagination","expected_pages":[[1,2,3,4,5],[6,7,8,9,10]],"actual_pages":[[1,2,3,4,5],[21,22,23,24,25]]}
```

