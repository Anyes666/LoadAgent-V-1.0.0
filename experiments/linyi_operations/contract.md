# LY-OPS-1.0 运行契约

整仓时钟以北京时间 2026-04-01 零时为原点，秒和各类区间均左闭右开。每票仅使用冻结的估计钟 101。旧的 BASE 原样复现。新情景依次遵循以下约定。时效双列。到场登记需求时刻为旧 scan，称 a。入口实际开始 SCAN 的模型时刻为 scanStart，称 s。逐票比较 a+48h 和 s+48h，等于期限算按时，不能用推迟收货证明时效改善。任何货主退接或专门处置均不计交付或正常离场。留置和责任移交之后的运输和收入未观测。

## 输入与业务

payload 继承原整仓 payload 的 tickets（旧数据未增字段）、params 等。新字段 design 与 design.json 相同，vehicles 为按中文车型名索引的 mm、door_mm、payload_g、limit_mm3。scenarios 的 id、name、branch、factor、closeS、hetero、mix、tier、strict、review、clock、forms、precision 为生效控制。variants[branch] 为与 tickets 顺序一致的新票数组，复用旧字段，新增 hard（旧风险或新增明确阻断）、generic、signals、reentry、intakeN。kind 是本情景候选最终分流 AUTO、FORM、HOLD。reentry 为真必须是原 FORM_LIMIT，先经留置复量再转专具。hard 强制 HOLD，在 ISO 路径。strict 下所有 generic 同样留置，独立分支 strict 的票表已作转换。HOLD 无单元，其他必须有完整单元。无任何企业金额、实到或签收数据进入引擎。原参数14个暂存位和各类载具库存沿用。缩板假设为可调式模块，按族供给，暂时不为每个不同外廓另设库存，不减少工时。

## 仓容与异常

容量为整票占用，IN 接货、WAIT 待核、ISO 隔离。设计值三元组是体积 m³、重量 t、票位数。体积占用为 ceil(申报立方毫米 × 6/5)，重量用登记克，受限至重新组具。factor=2 仅将 WAIT、ISO 三项容量除以 2。每区按进入队列顺序，不越过大票。任何单票单项超过容量须失败并保留证据。预约需求从 a 起在上游待卸队列，仓内没有给上游车队安置虚拟车位。没有实体场外容量结论。模拟入仓、退接与识别工时均为工程假设。

- 大小批次数 n 是按件数/20、重量克/1000000、体积立方毫米/2000000000 各自上取整的最大值。design.flow.times 中每个四元组表示固定秒数加 n、件数和最终搬运单元数对应系数。每项作业按实际开始同时占用资源，结束释放。保留原模型的 SCAN 和 REVIEW 服务时间。新作业的资源组合如下。
- 取得 IN 额度即排 UNLOAD (RECV PORTER MOVER)，完成后排 SCAN (RFID)，非 AUTO 另排 REVIEW (REVIEW)。decision 为初审完毕。普通可执行货物此后即排整票预留，取得 STAGE 和载具后排 FEEDIN (PORTER MOVER)，完成卸除 IN 额度，才启动各单元旧流程。
- HOLD 和 reentry 票初审后仍占 IN，排队等 WAIT 或 ISO 额度。取得后排 PUT（普通 PORTER MOVER，隔离 ISOTECH ISOMOVER），起讫前 IN 与目标均预留，结束释放 IN。目标额度保留至出区搬运完成。在目标区排 EXAM（普通 EXPERT，隔离 ISOTECH）。满足再量方分组假设的 reentry 输入才允许排 REPACK (EXPERT PORTER)，完成后按整票排 STAGE 和载具。预留后排 REJOIN (PORTER MOVER)，结束放开 WAIT，才启动专具作业。复核只是情景内假设。
- 其他 EXAM 完成后等下一次四小时整点外部责任接收确认。共用一组每期新额度，计量同上，严格按先后，剩余额度不结转。以 EXAM 完成秒严格小于整点为条件。获确认后排 HANDOFF，普通用 RETURNBAY PORTER MOVER，隔离用 RETURNBAY ISOTECH ISOMOVER。完毕才放开仓容。退接是预约的异常责任移交假设，外部承接方和后续处置不在场景中，未认定真实退回。不能计为达成客户运输。ISO 工位为登记与受控交接抽象，未证明货物可共处。

## 运输规则

作业完成和收货先发生，再按 IN、WAIT、ISO 顺序占位，最后尝试整票预留与启动作业。整票预留沿用先到且可容纳原则。同点、同组、同一关单窗只考虑最后一个已开车单，不往回找空余。保留原 MIX 关闭时同族，开启后仅将 PALLET 和 BAG 视为同一组，须加隔板。严格晚于预留时刻的下一关单整点为 close，FOUR 和 JOIN 为 4h，其余为 2h。每两小时固定六个机会，第一波从 02 时起。新车依开立顺序只取下一次不早于 close 的日历号（首号 0），不适于首票的短车位按规则失效，依次递进，空余过期，不按价格或利用率选车。首票确定车型及预定号 slot，取供时刻 call=(slot//6+1)×7200 秒。异构车顺序见 design.fleet.pattern，其余均为 9.6 米。后续票只能在现有车单规则下追加。

各车均限 7 个单元，门为 x=0，横向居中，固定方向，从最深位向外。端距150mm，同族地板相邻50，异族150含独立隔板。仅同票连续两普通托可在 tier=True 时上下成对使用独立支承梁，不压下货，不跨票。下货高不超过1100，梁板1250至1350，高层上抬及门洞检验。上层托仍消耗一个位置名额，按深度算工时。隔板和层板的重量及体积算入车，外廓约束见 design。装入总序中的1起序号分别列在 dividers 和 decks，新地板或上层单元开始 POSITION 前用 DOCK、FORK、INSPECTOR 加装对应 PARTITION 或 BEAM，分别 75、120 秒，普通托上层加16秒。普通托装车节拍按托中心到门的距离，用旧7档参考的分段线性插值，里外两端按4s/m外推，正值半秒向上。专具进厢基于同类旧时长加车长相对9.6米差值×4s/m。均为情景工时。目的站逆序卸货前后另计相同拆件与上层附加时长。供给时刻仅预约，实际门内车位与月台互锁沿用旧模型。

## 输出

BASE 原样。其余 result 的 ops、locks、stock、trips、orders、cuts、last 沿用 LY-WH 的字段。orders 另有 scanStart、inAt、inOut、zone（WAIT/ISO 或 null）、zoneAt、zoneOut、assessed、confirm、handed、reentry、queueAt（进入整票预留队列的时刻）。hold 为进 WAIT 或 ISO 的实际 PUT 结束，holdArea 为 zone。拒运依据保留在 reason。trips 另有 vehicle、slot、dividers、decks、lengthMm，carrier 为第一件类型。每车单位顺序和逐位坐标可独立还原。cuts 每项为统一秒、已正常离场、未正常离场、按 a 超时暴露、已外部移交、仍待入场。所有字段均按秒，缺失为 null。原生结果仅供模拟，不可实发。
