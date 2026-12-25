# 承托判定与车辆周转的文献边界

对本课题，值得检验的是一条具体的因果链。调度员在叫车时掌握哪些整票信息，决定哪些车型还有机会履约；车型和线路资格又决定一辆车在下一次承诺前能否重新投入。固定班次求最少用车、在三维装载中检查承压和卸序、用精确解对照启发式，均已有原始研究。这三项分别作为基线。项目目前最有辨识度的材料是预约提议、最终实运、终端周转和逐票离场可以在同一原账上逐一交叉验证。[本地文献身份复核](literature/verified.json) · [前一轮动态取货与未知到货近邻](../round-12-geometry-deadline/Novelty_Review.md)

| 一手研究及定位 | 原文支持的事实 | 对本研究的具体约束 |
| --- | --- | --- |
| Kliewer、Mellouli、Suhl，2006，*European Journal of Operational Research*，175(3)，1616–1627。论文和第一作者对该类问题的说明。 | 已有时空网络模型处理固定班次、多场站、多车型的车辆编班。 | 17 项同时占车而只有 16 台，是一条可独立核对的资源反证。把这种计数或给班次分车单独申报为新方法，缺乏依据。[作者单位书目](https://www.wiwiss.fu-berlin.de/fachbereich/bwl/pwo/kliewer/forschung/testpub/article_-a-time-space-network-based-exact-optimization-model-for-multi-depot-bus-scheduling/index.html) · [第一作者博士研究摘要](https://digital.ub.uni-paderborn.de/hsmig/download/pdf/3688) · [期刊 DOI](https://doi.org/10.1016/j.ejor.2005.02.030) |
| Krebs、Ehmke、Koch，2021，*OR Spectrum*，43，835–875，第 4、6 节。 | 作者分别建模货物受力、装货稳定性、可达性和轴荷，并在三维装载和车辆路径问题中评价多种约束。 | LoadAgent 的单一底箱、竖直固定姿态和声明顶载属于较窄的装载合同。本轮数据没有实际轴荷测量，用当前裁判不能作道路安全验收。[出版社全文](https://link.springer.com/article/10.1007/s00291-021-00645-w) |
| Tamke、Linß、Kuttner、Buscher，*European Journal of Operational Research*，331(3)，790–808，2026 年卷期。2024 年作者稿第 2.2 节定义 1、图 2 和第 5 节。 | 存在这样一类装载问题：增加货物可以补足承托面积，原本不可装的一组货因此变得可装。作者同时使用精确约束规划和启发式。 | 每一张不可行证书都绑定该阶段完整货单、给定车身和规则。不得把某一货单的支撑失败推广给所有增加了货物的货单。作者模型允许的支撑形式与本项目给定单底箱合同需分别核验。[作者稿及定义](https://arxiv.org/html/2402.14868) · [期刊 DOI](https://doi.org/10.1016/j.ejor.2025.10.010) |

本次于 2026 年 12 月 2 日用“fixed trips / multiple vehicle types / time-space network”和“three-dimensional loading / load bearing / support / infeasible route”等词组做定向检索。三项题名、年份及标识均经多来源核对。上述判断限定在各行列明的原始来源、章节和研究条件。已有成果可以支持一份可复核的机制短报。若要主张新的决策方法，下一道门槛是它能在首约时、同等计算预算下比简单诊断多识别出真正改变后续履约或现金的一组票，并在独立轨迹复现。[身份输入与定位](literature/citations.json)
