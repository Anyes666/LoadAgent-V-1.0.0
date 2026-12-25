# 长期研究团队

R31 的仿真组封存公开合同后执行，独立审稿对种子、输入、17 个运行原账、170 份几何记录和各车闭环作独立复算，PI 冻结经济与服务门、重算原始资金并接受不晋级裁决。总报告由 PI 综合，架构、算法和问答研究者核查各自证据，独立审稿保留反证与停止决定。[前瞻独审](round-31-holdout-continuous/Independent_Review.md) · [科研总报告](reports/LoadAgent科研总报告_R01-R31.md)

本阶段沿用五个 Sol 的专业分工。架构岗建立按原逐票时钟计费的下界，仿真岗运行真实报价和开装的消融，运筹岗给出小车严格整组证书，AI 岗独立回查七项目标与模型问答的实际范围。Astra 负责研究问题、成本界、原始证书及投入裁决。独立审稿人实际退回了混合多个因素的首约实验，并在首约小车没有开装时中止前瞻试验；完整荷载机制经过逐件归属及篡改反例才获验收。[真实否决](round-29-prospective-compact/Stop.md) · [派生证书独立审查](round-30-continuous-certificate/Independent_Review.md) · [七项目标核查](reports/研究结项目标核查_R28.md)

主负责人使用 GPT-6.2 Astra、最高推理强度。第二轮五个岗位由 GPT-6.2 Sol 担任，平台并发容量为主负责人加三个研究员，分批运行。首轮角色的评审记录作为工作起点。

| 角色 | 本轮推理强度 | 独立责任 | 交付 |
| --- | --- | --- | --- |
| loadagent_architect | High | 溯源真实导出字段和构造规则，列明实际合同缺口 | [数据合同](round-02-serviceability/Data_Contract_Audit.md) |
| optimization_researcher | XHigh | 独立几何和资源裁判，重建源订单始发清单，接受反例并复验 | [证书合同](round-02-serviceability/Certificate.md) |
| simulation_experimenter | XHigh | 运行真实策略函数和仿真事件，按分和按票核对各组 | [分阶段诊断](round-02-serviceability/Stage_Diagnostics.md) |
| ai_agent_researcher | High | 复用首轮实验，构造事实归属、异常分类与证据不足的规则对照 | [AI 证据实验](round-02-serviceability/AI_Evidence.md) |
| independent_reviewer | XHigh | 自行读原账、反证可行性、重算下界，并有权退回阶段结论 | [独立裁决](round-02-serviceability/Independent_Review.md) |

早期 AI 岗实例使用 XHigh，本轮执行实例使用后缀 `r02` 以切换为指定的 High，并沿用同一研究记录。Astra 负责冻结新核算设计、整合证据、采纳或否决晋级。审稿人实际否决了旧资源证书对整个调度的充分性，运筹组据此将原票、装载单元、资源与截止绑定后重新验收。[首轮分工](2026-12-01-first-round/Research_Team.md) · [决策登记](Decision_Log.md)

第三轮沿用仿真、运筹和独审三个岗位，分别从当时可见的队列、固定整票清单和原始费用／时序重建兰州三趟。第四轮由负责人预先固定四对场景并运行，独审从八份 World 原账重新核验，没有新增样本。[第三轮审稿](round-03-commitments/Independent_Review.md) · 第四轮独立复算（归档 `RUN_20261201_234735_price-reference/reviewer/recount.json`）

第五轮由运筹岗先在已公开案例冻结方法，仿真岗接收独立审稿人事前承诺的六个新种子，独审从原始费用、逐票和实际信息暴露决定否决。审稿人曾退回按最后就绪时刻确定截止的临时生成器，正式试验统一用 48 小时。第六轮由架构岗隔离出题和封存答案，AI 岗真实首答及自审，未见题库的原实验科学家 High 独立复核同初稿并核查三次原生计量；独审另用错绑证据驳回引用充分性。第七轮由仿真岗独立构造三种后续，审稿人核证首动作前缀并拒绝把两个未结车的资金差当最终节省。[前瞻预注册](round-05-prospective/Independent_Review.md) · [问答审查](round-06-grounded-qa/Independent_Review.md) · [车辆承诺终态](round-07-hidden-suffix/Independent_Review.md)

第八轮由运筹岗在隔离副本中启用已归档的预约排他，负责人和独审各自从原始分币与逐票账复算有限菜单。架构岗随后在三个授权项目中核对改约或取消权限、承运响应和结算证据，确认材料只能支撑当前两个首动作。

第九轮由 Sol 运筹岗推导时窗容量界，Sol 仿真岗执行四个世界，Sol 独审对五个车籍反例行使否决。负责人据此修订了车型字段与终局校验。架构岗把四份合成原账做成标准库复核包，负责人在单独空目录再次验证。第十、十一轮沿用仿真岗，另聘 GPT-6.2 Astra High 独立审稿，事前分别核对 83 和 84 项用源，事后按原车周期、逐票和分币账否决了计数、延缓和附加评分规则。[有限车源独审](round-09-finite-fleet/Independent_Review.md) · [提前开单独审](round-10-advance-notice/Independent_Review.md) · [暂缓独审](round-11-defer-commitment/Independent_Review.md)

第十二轮由 Sol 运筹岗构造见证，Sol 独审发现首版只改变一张后票且未等书面放行。负责人保留该版为额外探索，重开四份输入，独审放行后执行原定同形后票的八个排程。Astra High 的新颖性反审指出第一组仅总占地就可区分，促成第十三轮等面积检验。运筹岗重绑新源票，Astra High 再从独立连续位置证明、允许旋转的反例、实际资源与费用复核八个排程。第三至十三轮的在线策略决策均只在隔离研究中发生。[首版偏差与修正](round-12-geometry-deadline/Independent_Review.md) · [学术反对意见](round-12-geometry-deadline/Novelty_Review.md) · [等面积独审](round-13-equal-area/Independent_Review.md)

## 第十四至十八轮的交叉核验

Sol 架构岗从两份档案重建 23 趟，绑定 556 票与资源时钟。Sol 运筹岗以原摆位和承托竞争判据构造必要与可证两图，Sol 仿真岗执行周转及备用车的静态反事实。Sol 独审要求原柱移动后核对实际底座身份，另用有理数和整数匹配独立复算。Astra High 外审以原日志、逐车工作链和下界校验费用与最小车队；PI 独立复核货单提议、匿名车队容量和阶段结论。AI 助手岗沿用前一阶段问答盲测，本阶段未新增模型问答。五轮均为离线证书或计数查验。[团队实质分工及证据](reports/混合货装载与最少备用车数.md)

## 第十九至二十二轮的交叉验证

Sol 仿真岗从真实原生调用生成两类隐藏后续、封存八次运行和一次裸对照。Sol 运筹岗在开封前固定同预算诊断，在新的拥挤货组上执行高密度报价检验。Sol 独立审稿人两次用独立种子承诺，审查观察隔离、分层覆盖、双阶段放行并逐车逐票重算；它要求更正抽样顺序和几何归因。PI 冻结两项首约干预、运行 16 次完整 World、保留原坐标并另证全排程。Sol 架构岗从 24 份原账复核车辆链和后续费用；Sol AI 岗按十问七项核对已运行的模型及其证据边界。此阶段没有新增模型操作员问答。 [独立审稿](round-19-prospective-mixed/Independent_Review.md) · [车源事件链](round-21-quote-identity/Mechanism.md) · [拥挤货组独审](round-22-dense-admission/Independent_Review.md) · [目标复核](reports/科研目标与证据索引.md)

