# LY-CAL 逐票与资源复核接口

全部时间为整数秒。开局为起点 0，观察窗 [0,horizon)，时刻 horizon 的到货留给下一窗口。所有服务、占用采用 [起,止)。同时事件先释放后占用。原生时钟数组包含截点、每次到达、各项操作始末、波次、外购离场、车辆进场、门检结束、开始靠台与离场，不要求包含未被使用的时刻。

## 输入和输出

- data 为 Python 字典，也是内嵌 JSON。stream 元素 [到货秒, 模板下标]，顺序号 i 从 0 开始。templates 同 profiles.proposals.json，仅批量候选保留 units。truck 为 17.5 合同车模板。rules 同 flow.runtime()。horizon 为观察窗秒数。
- arm 是 data.scenarios 中单个元素，同 flow.scenario。plans[模板下标] 的 jobs 为有序操作数组，含 op,seconds,roles。book 是外购预约负荷。raw/floor 是未乘动线余量的原始三维容量向量。stock 按本票一次领取数。limits/pools/stock 是可用量。
- result 为某一臂的字典。events 是列表，每票一行，按 i 排列。元素为 [ready,call,exit,trip,slot,*starts]，starts 与 jobs 对齐。外购 trip=-1，slot 是集运窗结束时刻，call=HANDOFF 开始，exit=slot+delay。自营 slot=-1，trip 为 trips 数组下标，HANDOFF 开始记 -1，call=车次决策时刻，exit=自营实际离场时刻。ready 为倒数第二道操作完成时刻。scan 为 SCAN 完成时刻，来源为 starts[1]+8。last 为最晚 exit。
- result.trips 为列表，每项 {ids:[订单流下标], token:整数从0起, call:决策, arrival:车辆到场, gate:门检开始, dock:开始靠台, exit:整车离场, load:装载秒数, mass:整车货物毛重克, cube:整车货物外廓立方毫米, area:占地平方毫米, cycles:叉次}。自营校验用另一路 Python 三维装载。result 不含登记毛利或现场凭证。

## 区域、窗口与工位

- 每项作业在各自占用时间内锁定所列 roles。ISO 从 UNLOAD 开始到 HANDOFF 完成独立占用 ISO。其他票从 UNLOAD 开始占用 IN。zone=WAIT 时于 PUT 开始从 IN 转至 WAIT。没有自营备货的票保留该区域直到 HANDOFF 完成。
- bulk=true 的票于 REJOIN 开始从当前位置转 FLOOR，持有至 HANDOFF 完成或自营 exit。同时领取 stock，按 REJOIN 起点落在的 [k*station,(k+1)*station) 补给窗合计。REJOIN 开始到 ready 占 STAGE。区域第一维在每票分别向上乘 6/5，再累计。IN, WAIT, ISO 用 raw。FLOOR 用 floor。移交 HAND 仅按预约窗独立约束，不乘余量。
- 每票外购预约 slot=(HANDOFF完成秒//window+1)*window，严格取下一班，预约成功后方可开始 HANDOFF。每个 slot 的 book 总量 ≤ limits.HAND。所有通道共享这组额度。持有物的本仓时钟止于 HANDOFF 完成。外部待班 [HANDOFF完成,exit)，容量上界为两窗，按 book 累计。外部第三方车辆及到达目的站的时钟不得用于本仓减库存或提前确认实车发车。
- 车源 token 从 call 到 exit+turn_s 独占。到场=call+response_s。PARK 从 arrival 到 dock，GATE 从 gate 到 gate+rules.gate，dockRoles 从 dock 到 exit。exit=dock+rules.dock+load。所有门检、靠台均在车辆抵达和对应作业完成后。
- 普通整车候选只来自 bulk=true 的齐货未处置票，每 decision 秒按固定单点、整票顺序评审。整车不足 3,000 元不叫，缓冲到首次满足 24 小时账龄的评审后回退外购。账龄按 ready 算。先整车后移交。禁止使用未到达信息。
