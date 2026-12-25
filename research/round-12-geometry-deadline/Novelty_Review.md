# 学术增量反对审稿：装得下能否改变按时发车保证

**当前材料足以写一篇可复核的机制案例或研究短报，尚不足以支撑一篇以新在线算法、一般三维理论或经验证效为主贡献的论文。** 2022 年已有原论文在异质车队、客户时间窗、行车途中新增或修改订单的同一模型内联合处理三维配载。第十二轮可保留的具体命题是，箱形改变整票与车型之间的可行边，进而改变固定仓端期限下的最坏迟票数。首版静态记录得到 1 与 0，但只改变了第二张后续票，且先于独立放行执行；它只能作为偏差版本的探索性见证。后续若要把它升格为方法论文，需要显示哪些更难的实例无法仅靠便宜的容量筛选解决。[直接近邻原论文](https://doi.org/10.1016/j.tre.2022.102812) · R12 冻结设计（归档 `RUN_20261202_010200_geometry-deadline/run_contract.json`） · 首版八份静态排程的验证输出（归档 `RUN_20261202_010200_geometry-deadline/proof/verification.json`）

## 三篇原论文把边界定在哪里

| 原论文与定位 | 作者实际解决的问题 | 对本项目主张的判断 |
| --- | --- | --- |
| Giménez-Palacios 等（2022），*First-mile logistics parcel pickup: Vehicle routing with packing constraints under disruption*，摘要、第 5 节算法 1、第 6.1.2 与 6.3 节。 [高校馆藏全文](https://ruidera.uclm.es/bitstreams/e990e3b1-9c51-422a-9105-68ab3b399b5a/download) | 异质车辆途中接到新增客户及改件需求，路线重排必须满足三维装载，比较三种可用车辆数量限制，含固定初始车数，并有动态算例。第 6 节给出程序入口。 | 足以否决“首次将动态需求、有限运力和几何配载联合考虑”。论文着眼在途取货及干扰后重排；本项目关心首票离仓前不可撤回选择、具名线路资格、按票截止和发车后固定回程。目标与承诺时点不同，不能直接套用论文的节车或服务结果。[作者程序](https://github.com/ivangipa/FirstMile) |
| Delong、Farhadi、Niazadeh、Sivan、Udwani，*Online Bipartite Matching with Reusable Resources*，作者稿第 2 页“Problem Formulation”。[高校馆藏全文](https://knowledge.uchicago.edu/record/16713/files/DFNSU-Nov-25.pdf) | 请求依次揭示可匹配边，一份资源被占用已知时长后可再用，研究相对离线最优匹配数的竞争比。 | R09 在期限内让共享车无法返回，使一条未来线路缺一个服务名额；这是经典在线匹配结构的一项具名运输实例。R09 的 `1/2` 是两条冻结未来上对手预先固定未来时的最坏期望**迟票数**；该数不能写成通用竞争比。[作者预印本](https://arxiv.org/abs/2110.07084) |
| Ferreira 等（2025），*Exact Methods for the Split Delivery Vehicle Routing Problem With Two-Dimensional Loading Constraints*，问题定义的 R2、R4、L1–L5。[期刊原文](https://onlinelibrary.wiley.com/doi/10.1002/net.70000) | 模型列出重量与面积条件，还要求固定朝向、二维正交排布、无重叠和可按序卸货；允许拆送，每车至多跑一条路线。 | 地板面积和实际可排性早已有清楚区分。不可把当前面积排除包装成新的二维装箱方法。本文的拆送合同也不能直接作为本项目整票同车的定量对照。 |

## 四轮证据各能支持什么

- **R09 提供紧的小型下界。** 在两种固定后续流中，首票截止早于后续路向揭晓；两辆共享重车各能服务不同的相邻线。选定一辆，必有一条未来线路在截止前缺车。证书使抽象例子与响应、装货、回程、仓内资源和费用一致。实例验证有价值，独立作为新的匹配理论，增量很小。[R09 证明和量词](../round-09-finite-fleet/Capacity_Proof.md)
- **R10 与 R11 限制候选规则的适用性。** 只读已开未齐票数的一次换车，既救回一张重票，也在另一流使一张重票错过同样期限。暂缓规则则在相邻线窗口各省 120 元等待费，在本线补货窗口让两票各晚 1,800 秒；看到重票时的严格换车建议还可能被自己的等待条件压下。第十一轮是看过第十轮后设计的机制检验，两轮均不能估计发生概率、稳定优势或企业收益。[R10 独审](../round-10-advance-notice/Independent_Review.md) · [R11 独审](../round-11-defer-commitment/Independent_Review.md)
- **R12 提供受控的表示差异。** 两种后续票同为 45 箱、9,000 公斤、6.9255 立方米，单箱均可进入车厢。首票始终用宽底箱。首版原件中，两张后续票均为宽底时，首车选择在哈尔滨／长春分支形成 `(1,0)`、`(0,1)` 的 24 小时迟票矩阵；仅把 B2 换成窄底、B1 仍为宽底，四格均可达到零。初始书面合同要求另一族的 B1、B2 同为窄底，首版又早于独立放行，因此这八份静态格子属于偏差版本；零动态 World。修订版 `proof/v2` 专门复核原定的两张窄底后票。此处记录首版构造与修订合同的边界；修订版最终数值须以其自身放行记录、输入及独立技术审稿为准。下界须由面积、时钟和资格约束给出，上界须有可执行排程。书面合同（归档 `RUN_20261202_010200_geometry-deadline/inputs/pi-design.json`） · 首版原始订单（归档 `RUN_20261202_010200_geometry-deadline/proof/inputs/FC-HB.json`） · 修订版程序（归档 `RUN_20261202_010200_geometry-deadline/proof/v2/verify.py`） · 首版分格证据（归档 `RUN_20261202_010200_geometry-deadline/proof/verification.json`）

**最强的反对意见来自一个漏掉的标量。** 宽底票需要地板面积 `45 × 90 × 45 = 182,250 cm²`，窄底票需要 `45 × 75 × 40 = 135,000 cm²`。小车只有 `680 × 245 = 166,600 cm²`，大车有 `235,200 cm²`。用「重量、体积、件数、单箱能否进入」描述的两组货相同；加入总占地面积即可区分。这一数值已解释本例小车对宽底票的排除，正向可装另有具体排布见证。因本例中的四个单票／车型组合都已有明确几何真值，按本例的面积判据查表就能恢复同一组边。该结果不能推出复杂几何求解优于增强后的容量基线，也没有排除不同箱形在相同占地面积下需要更细致判别的可能。原始面积、布局及单票探针（归档 `RUN_20261202_010200_geometry-deadline/proof/verification.json`）

**可以称为“用三维坐标和装序证书核验的二维地板排布”。** R12 固定直立、禁止堆叠，各箱落地，改变底面边长的同时调整高度以保持外廓体积，关键容量损失发生在地板。验证器能核验给定的长宽高、坐标、边界、碰撞和装序；给出合法摆位是可行正证，启发式没有返回摆位不能单独证明无解。本轮没有检验多层支撑、任意旋转、一般三维装箱搜索的完备性或全局最优性。工作台中另有受限堆叠代码，其实现范围和本轮实验覆盖应分别描述。[仓端装箱实现](../../warehouse_execution/competition_docks/economic_20h/batch_pack.py) · R12 证明与布局核验代码（归档 `RUN_20261202_010200_geometry-deadline/proof/verify.py`）

## 仍值得研究的命题与停止条件

可证伪的问题是：**在有整票期限、跨线资格和车辆周转的在线发运中，哪些几何信息值得在车辆承诺前计算？** 研究对象可限定为到货时才揭示箱形、首车不可撤回、固定仓端离场期限的实例族；用能否正确判断整票—车型可行边，以及因此错过多少票作指标。已有证书可以作为小规模真值。下一阶段属于新工作，本审稿没有运行以下实验。

1. **先挑战面积解释。** 事前冻结成对实例，同时匹配件数、毛重、体积、总占地面积及单件可进；给出一个布局正证和一个有数学依据的不可行负证，并能证明二者导致不同的时限匹配缺口。若便宜的面积或固定朝向行列容量筛选已恢复全部关键边，就停止以通用几何求解器为卖点；保留结果为所需信息的边界说明。
2. **再挑战独立算法价值。** 在同一公开信息和计算预算下，对照原生排序、面积加方向性容量筛选、具有相同时间展开及回程合同的匹配方法，仅替换几何判别环节。记录错边、超期票、决策耗时、求解超时、费用以及最坏的单票变化。若更精确的判别没有在预先指定的未见实例上改变任何可执行承诺，或唯一增益来自查看未来、增加运力和延长计算预算，则停止“改善在线调度”的主张。
3. **决定论文类型。** 若只保有这一个三票构造，以技术短报、可复现教学案例或基准附录结题。若要做理论论文，应给出覆盖一类实例且有匹配上下界的结果，明确何时几何约束改变最坏保证；若做算法论文，需与直接近邻方法在共同可映射的合同上比较，并用单独保留的实例检验收益与失效范围。未取得能保持装货物理、时限和运力语义的公开或获准数据时，停止现场成效主张。

## 本次检索记录

2026-12-02（北京时间），两批网页学术关键词查询，共七式。第一批检索动态路由、三维装载、在线可复用资源，第二批围绕在途新增请求、动态取配与货箱几何收窄。找到直接联合近邻后停止扩展检索。正文选取三篇原文，分别核对直接联合问题、最接近的在线资源模型、最接近的地板几何基线。下列原词可用于复查。该范围不足以确定新颖性优先权。

```text
"dynamic vehicle routing" "loading constraints" "three-dimensional" dynamic requests packing dynamic logistics pickup delivery three dimensional loading online heterogeneous fleet packing
"dynamic" "two-dimensional loading" vehicle routing online dynamic requests integrated packing dispatch fleet loading dynamic pickup delivery
dynamic pickup delivery problem three-dimensional loading constraints online reoptimization routing packing vehicle dynamic arrivals multiple trips
online bipartite reusable resources matching adversarial service times vehicle assignment paper reusable resources matching Goyal reusable resources
"dynamic" "three-dimensional loading" "requests" "dynamic vehicle routing" real-time incoming orders three-dimensional loading dynamic routing packing new customer requests vehicle loading dimensions online
dynamic fleet management "packing constraints" booking control routing dynamic arrivals orthogonal packing freight delivery attended home delivery 2d packing dynamic requests
online "two-dimensional packing" delivery booking "routing" geometric packing demand arrivals vehicles dynamic packing pickup routing boxes
```
