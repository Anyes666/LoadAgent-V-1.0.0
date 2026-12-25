# 文献近邻与科研新颖性

**固定专线是否应当等货、装载结果能否反馈给上层、考虑多车型是否提高经营效益，都有直接的先行工作。** LoadAgent 若要提出可辨识的贡献，需要说清哪些当时可见的几何或资源信息改变了哪一次预约，以及在同等履约、同等搜索预算下剩下多少净收益。

本轮是定向先例检索。关键词覆盖带三维装载约束的车辆路径、带截止的集运放行、随机货物组合、商贸物流专线延时发运、月台资源与优化建模助手。复核出版社、作者机构存档、同行评审会议或作者开源仓库，并阅读用户材料中最贴近场景的学位论文。共核对 18 个 DOI 的多来源文献身份；公开会议论文与本地学位论文另按原文定位。没有做数据库全量去重或系统综述，优先权仍是开放问题。核心身份核验（归档 `RUN_20261201_224127_first-round-audit/citation_verification.json`） · 补充身份核验（归档 `RUN_20261201_224127_first-round-audit/tables/supplementary-citation-checks.json`）

## 最接近固定专线业务的本地原著

下表的页码为 PDF 文件页序。学位论文的机构、作者与年份取自题名页，结果按作者报告的算例口径理解。

| 研究 | 原问题、方法和结果 | 对本课题的直接影响 |
| --- | --- | --- |
| 陈星，《考虑运营效益的商贸物流专线配载优化研究》，北京交通大学硕士专业学位论文，2023。第 1、3 页。 | 将票款和车型运输成本合并为专线经营目标，以遗传算法和容重比平衡法对比立即和可延时发货。作者的线路算例中，延时策略改善了运营效益及重量、容积利用率。 | “多车型、可延时发货、以利润评价”已有直接先例。须比较未知未来到货和实际经营约束下的增量。本地原文（原作者本机） |
| 翁新月，《考虑路径规划的商贸物流集配中心配积载问题研究》，北京交通大学硕士学位论文，2024。第 3、34 页。 | 预配载后联合优化三维装箱和路径，显式整票约束，放松后进先出、允许多次服务目的地；用混合启发式和遗传算法做临沂算例及放宽卸货规则的对照。 | 同校同类场景已研究“整票三维装载与上层联合”，且卸货与路径自由度与日常专线不同。新模型应保留各自的装卸合约。本地原文（原作者本机） |
| 郑毅，《商贸物流园区多车型货物配积载优化研究》，北京交通大学硕士专业学位论文，2024。第 3、34、54 页。 | 建立确定与不确定车辆到达下的多车型模型，以块空间启发式求解。园区算例比较货物、车型、时间和惩罚变化的影响，并专门讨论入库量方后才获知的字段。 | 车源不确定与字段晚获知都有场景先例。新研究要实际冻结信息时钟，分别扰动“车晚到”和“尺寸测错”。本地原文（原作者本机） |
| 周传涵，《考虑订单时效约束与回程期望收益的多车型配载优化研究》，北京交通大学硕士学位论文，2026。第 5、40–42、72 页。 | 在按日跨期的发运规则中纳入急普货、容重适配和概率回程收益，使用改进遗传算法。作者报告在自己的企业订单算例与即时发运对照中车辆使用成本平均下降 7.82%。 | 与 LoadAgent 用户提出的耦合问题最接近。可比较的未决问题在事件级预约、整票三维可行证据、作业资源与尾货履约。论文中的数字只属于原算例。本地原文（原作者本机） |

## 公开研究与可复用标尺

| 原文身份 | 方法与原文结果 | 可复用部分及边界 |
| --- | --- | --- |
| Gendreau、Iori、Laporte、Martello，*A Tabu Search Algorithm for a Routing and Container Loading Problem*，Transportation Science，2006。 | 外层车辆路径搜索调用内层三维装载搜索，含运输实务约束。作者用改造基准和真实实例评估算法。 | 是“联合”已有的直接先例。其静态路径目标和日常工作台的固定线路、未知到货不同。证据取自出版摘要。[原文](https://doi.org/10.1287/trsc.1050.0145) |
| Tamke、Linß、Kuttner、Buscher，*A branch-and-cut algorithm for vehicle routing problems with three-dimensional loading constraints*，European Journal of Operational Research，2025 年在线、2026 年卷期。 | 用外层分支切割、内层精确约束规划及几何启发式，证明若干既有基准的最优性。第 2 节给出支撑约束下添加货物反而可恢复可行性的反例。 | 对子集无法摆放的判定不能任意扩展到超集。须核对其支撑谓词与本地单父全支撑约束。开源实现提供可核验实例；外层求解器与本地依赖不同。[全文](https://doi.org/10.1016/j.ejor.2025.10.010) · [作者代码](https://github.com/felicze/3l-cvrp) |
| Higginson、Bookbinder，*Markovian Decision Processes in Shipment Consolidation*，Transportation Science，1995。 | 以离散时间马尔可夫决策过程决定继续集货还是立即放行，作者在其假设下发现自营与公共承运的最优策略结构可能不同。 | 比较时先锁定承运模式和计费方式，再评价货量或时间阈值。证据取自出版摘要。[原文](https://doi.org/10.1287/trsc.29.3.242) |
| Klapp、Erera、Toriello，*The One-Dimensional Dynamic Dispatch Waves Problem*，Transportation Science，2016 年在线、2018 年卷期。 | 在动态波次选择是否发车及服务哪些已知请求，目标含运行成本与未服务惩罚。给出确定性动态规划、随机情形策略及界，构造自适应决策可明显优于预定策略的情形。 | 可借用信息集、不可提前看未来和未完成义务。单车、一维目的地及旅行成本限制其直接迁移。[出版社](https://doi.org/10.1287/trsc.2016.0682) · [作者稿](https://www.isye.gatech.edu/~atoriello3/DDWPv2.pdf) |
| van Heeswijk、Mes、Schutten，*The Delivery Dispatching Problem with Time Windows for Urban Consolidation Centers*，Transportation Science，2017 年在线、2019 年卷期。 | 观察在手订单、预告和随机到达，用近似动态规划估后继成本，并用整数规划选动作。作者报告在玩具规模其最佳基函数组合对最优值的误差小于 3%。 | 是剩余票价值最重要的算法基线之一。需要额外实验证明三维信息在固定专线及不可逆预约中的增量。[出版社](https://doi.org/10.1287/trsc.2017.0773) · [作者稿](https://ris.utwente.nl/ws/files/24838404/delivery.pdf) |
| Zhou、Li、Bian、Zhang，*Airfreight forwarder’s shipment planning: Shipment consolidation and containerization*，Computers & Operations Research，2024。 | 同时考虑运输计划、交付时间和三维集装；论文以混合整数规划、内嵌装箱的随机键遗传算法和商业求解器作数值比较。 | “合单与装箱”整体建模已有邻近运输方式先例。摘要不能证明其已解决陆路事件到达及月台占用。出版社摘要转载明确标明授权。[DOI](https://doi.org/10.1016/j.cor.2023.106443) · [授权摘要](https://trid.trb.org/View/2277460) |
| Christensen、Erera、Pacino，*A rolling horizon heuristic for the stochastic cargo mix problem*，Transportation Research Part E，2019。 | 在给定航线上考虑既有预订、需求不确定、船舶吃水与稳性，滚动优化货物组合；论文报告在其算例中用合理时间获得高质量解。 | 不确定需求、既有承诺和装载约束的组合已有先例。货车的装卸可达性与仓储工艺要另建模。[作者机构页及接受稿](https://orbit.dtu.dk/en/publications/a-rolling-horizon-heuristic-for-the-stochastic-cargo-mix-problem/) |
| Nie、Qin、Peng、Zhou，*Coordinated Scheduling of Automated Loading Platforms in Commercial Logistics*，Journal of Advanced Transportation，2025。 | 联合确定车辆顺序、月台与自动导引车分配，用模拟退火同先到先服务比较。作者算例中月台利用率提高 4.4%，最后发车提前 95 分钟。 | 在本项目里，把设备瓶颈和信息缺失分开做压力试验。这里的指标是原论文的月台利用率和发车时刻。[期刊全文](https://doi.org/10.1155/atr/1463346) |
| You、Yu、Ouyang、Li，*Four-dimensional spatial-temporal packet encapsulation in the Cyber-Physical Internet: A reinforcement learning approach*，Transportation Research Part E，2026。 | 在异构容器中同时选择货物分配与三维装入，采用深度强化学习和图形处理器加速；作者报告在其计算实验中优于所选启发式。 | 其近实时处理要求和容器模型为计算时限研究提供对照。陆运的到货可见性、承运服务和开装经营放行另需实测。[期刊原文](https://doi.org/10.1016/j.tre.2026.104843) |
| Huang、Tang、Hu、Jiang、Zheng、Ge、B. Wang、Z. Wang，*ORLM: A Customizable Framework in Training Large Models for Automated Optimization Modeling*，Operations Research，2025 年卷期。Ahmaditeshnizi、Gao、Udell，*OptiMUS: Scalable Optimization Modeling with (MI)LP Solvers and Large Language Models*，ICML，2024。 | 前者用合成题训练建模模型并在多套基准评估；后者把建模、代码和求解校验串联，在作者数学规划题集优于提示基线。评价对象是数学规划建模或求解任务。 | 本地需另测中文约束的业务含义、未知字段的澄清、受限候选是否可执行、人工正确结案所需时间。原论文的正确率无法作为线上发车质量。[ORLM](https://doi.org/10.1287/opre.2024.1233) · [OptiMUS 会议原文](https://proceedings.mlr.press/v235/ahmaditeshnizi24a.html) |

## 创新筛选

**已有覆盖。** 延时发货、容重平衡、对车辆到达不确定性的响应、三维装载与上层组合、估计下游货物价值、月台多设备调度、语言模型加求解器，均能找到对应先例。公开的独立装载核验器也可参考。[装载校验器论文](https://doi.org/10.1007/s10479-023-05238-0) · [作者仓库](https://github.com/CorinnaKrebs/SolutionValidator)

**可检验的差异。** 固定专线、整票不可随意拆开、已预约车辆有费用、月台和暂存有独立时钟。先给小实例提供可行见证、不可行证明或未知状态，再测试在同候选机会下，诊断与余货价值带来多大的可重复边际改善。这能作为论文问题。单一工程阈值反例本身还不足以成文。[两项候选题与停止条件](Research_Proposals.md)

检索截止本轮。各研究员补充的算法、技术论文和开源对照保留在[运筹原稿](reviews/Algorithm_Review.md)、[AI 原稿](reviews/AI_Agent_Research.md)及[独立初审](reviews/Reviewer_Prior.md)，其中标明了原文、摘要和实现所支持的结论。
