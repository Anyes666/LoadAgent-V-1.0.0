# LY-WH-1.0 事件契约

仿真秒自 2026-04-01 00 时北京时间起算，所有区间左闭右开。未知数值为 JSON null。中央模型以三项计量守恒为不可变条件，采用整数克、毫米、立方毫米和秒。

## 输入

- payload.tickets 为数组。每票 id、lane、stop、route、hint、kind、reason、pieces、weightG、declaredMm3、scans 三个入仓估计秒、units。基础 kind 取 AUTO、FORM、HOLD。基础 HOLD 原因非空且 units 为空。基础可处理票的 units 中每单元有 id、pieces、netG、tareG、grossG、declaredMm3、mm（装车长宽高）、carrier、times（工序 ID 到秒）。id 为 C0001.1 形式。净重、件数、体积分摊总和等于票面。整票的 carrier 一致，普通托 PALLET，专具使用 BAG 等六类代码。件数不会拆车。
- payload.params 字段为 horizonS、waveS、offers（每波单程供应上限，未用即失效）、stockS、stock（每类最大库存）、stageCount（统一独立存位数）、pools（资源角色到实例数）、holdMm3（暂留额度）、truck 含 mm、door_mm、payload_g、limit_mm3、maxUnits、gapMm、endMm。实际资源名 角色.1 到 角色.N，按最小空闲号分配。STAGE 单独处理，其数量等于 stageCount。pools.REVIEW 由情景 review 替换。作业资源、储位和门内车位受限。门外车辆队列、未进线货物和暂留超额需求未设置虚构的场外物理容量，不将排队需求列为已入位。
- 1.1 修订的 PARK 从 CHECKIN 开始持有到 BACK 完成。门外等待从 arrive 至 CHECKIN 开始。门检服务和已检待台分开计。车厢两端名义留量各 150 mm，覆盖模型车壁、端梁的内伸。普通托的 times.LOAD 为第一纵向位节拍，车上实际 LOAD 由 params.palletLoadS 按整车托序取值。专具保持各自时长。stopLanes 只含研究网点与线路代号，业务时钟采用最高精度为秒的估计。
- scenario 字段 id、name、precision 布尔、forms 布尔、clock（零始下标）、review（复核席位数）。route=PRECISION 且 precision 关时 AUTO 改 HOLD 原因为 PRECISION_BLOCK。FORM 且 forms 关时改 HOLD 原因为 FORM_OFF。原有 HOLD 留置原因沿用。scans[clock] 为入仓时点。

## 输出

- 每情景 result.orders 数组，每条 id、kind、reason、scan、screen（SCAN 完成秒）、decision（审核完毕，AUTO 同 screen）、reserved（领用整票存位与载具秒）、ready（全部实际入位秒）、trip（车号）、exit（仓门驶离秒）、hold（留置秒，同 decision）、holdArea（HOLD 或 OVERFLOW）。对不适用字段一律 null。保留到业务清场，不在 72 小时删票。留置无装车状态。留置区额度按申报体积顺序分配，余量不足保留在原收货环节 OVERFLOW，未声称实际库容。
- result.trips 数组，每车 id、stop、carrier、orders 票号数组、units 单元号数组、close（占位所在波次右端）、call（实际取得供给秒，为不早于 close 的波次右端）、arrive（到门）、check（门检完成）、ready（所属票 ready 最大）、back（开始倒车）、exit、bay（DOCK.1 等）、placements。每项 placement 为 [单元号,x,y,z]，单位 mm，左下近门角为原点，按 units 数组顺序从最深处开始排，长边沿 x，沿 y 居中，z=0。车头和门端各保留 endMm，相邻单元间 gapMm。票和单元顺序固定，所有车均完成驶离，任何死锁或供给长期不可用都应报错。
- result.ops 每行 [owner,step,ready,start,end,[资源实例名...]]。owner 为票号、单元号或车号。所有资源在作业期间必须归该 owner 持有（不在此行列出其他持有人的资源）。队列进入 ready≤start<end。result.locks 每行 [owner,资源实例名,start,end] 表示实际持有周期，包含等待。实例不可重叠，不允许相同 owner 也重复加锁。STAGE 持有人是 unit，从整票 reserved 起，至该单元所在车对应 PRESENT 或 FORM_PRESENT 结束释放。所有其他锁应与同一 owner 至少一个作业对应。车载相关 POSITION、PRESENT、LOAD、FORM_PRESENT、FORM_LOAD 都归车号 owner，每车按 units 串行依次 POSITION→PRESENT→LOAD 或 POSITION→FORM_PRESENT→FORM_LOAD。其余整车步骤顺序 BOOK、INBOUND、CHECKIN、BACK、PREPARE、所有单元进车、SECURE、EXIT。整个 DOCK 自 BACK 开始到 EXIT 结束独占。单元作业最后一步为 TRANSFER（普通另有 RETURN，不阻塞 ready）、FORM_TRANSFER。每票 SCAN 一次，非 AUTO 在此后进行 REVIEW 一次。车次、单元、票的全量工艺由主代理另验。
- result.stock 每行 [t,carrier,delta,balance,owner]，初始为零，0 时与后续 stockS 整倍数补足上限（只记录正数补量，owner 为 SUPPLY），每张领用票只在 reserved 记一次负数（owner 为票号，量为全票单位数），不可超扣或虚增。用后随车离开，无空载具回库。
- 时钟 clock 是本情景 step 实际唤醒时间数组，严格递增。覆盖所有队列、起讫、出入库、所有锁及库存时刻。ops、locks 可能依完成顺序而非开始时间排序，stock 按写入先后排列。仿真不接受部分票成功。运输、费用是独立回看，均不反馈放行。
