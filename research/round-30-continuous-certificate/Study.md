# 第 30 轮｜完整报价证书贯穿复询与实际开装

**在已公开的 P02 集中带，持续使用完整报价证书并在真实开装补齐货单，少支出 1,700 元，49 票均保持原离场秒。** 小车从真实预约到实发全程承运同一组 6 票，所有车辆和仓内承诺在结案前闭合。单独改持续报价会遗漏一张票，需要再发一趟，并且增加 5,700 元。均摊带原生已用小车装全组，两个新臂均与原账相同。证据见 四次正式世界汇总（归档 `RUN_20261202_035000_continuous-certificate/simulation/worlds-01/summary.json`） 和 集中带组合臂逐票账（归档 `RUN_20261202_035000_continuous-certificate/simulation/worlds-01/concentrated/AB/per-ticket-diff.json`）。

| 已公开输入 | 原生及仅修开装（元） | 持续报价 A（元） | 持续报价及实装补齐 AB（元） |
| --- | ---: | ---: | ---: |
| P02 均摊 | 51,450 | 51,450 | 51,450 |
| P02 集中 | 45,200 | 50,900 | 43,500 |

四个新世界均离场 49 票，24 小时和 48 小时迟票均为 0。独立车籍和分币复算全部清账。表中款全为实际运输费，原等候费及截止等待费均为 0。两条带新臂的截止无在途、未付锁价、未履行车源承诺和资源占用。证据见 A 独立车籍与费用（归档 `RUN_20261202_035000_continuous-certificate/simulation/worlds-01/concentrated/A/named-ledger-recheck.json`） 和 AB 独立车籍与费用（归档 `RUN_20261202_035000_continuous-certificate/simulation/worlds-01/concentrated/AB/named-ledger-recheck.json`）。

## 从原生报价到真实承运

第 149,700 秒，集中带原菜单仍有 V3-01 小车 5 票和 V3-02 大车 6 票。A 和 AB 都用当前 6 票、8 件构造严格完整报价，将 V3-01 报价范围改为 6 票，再交原排序。只有票数排名项变化。初次两辆均在市场时，同票数下小车价格 5,700 元低于 7,400 元，原排序选小车。同秒复询时，小车已被叫，原排序优先同票数已承诺车辆。T00004 开装前 14 次适用报价中，同一证书分别覆盖市场、已叫及在场状态，开装前最后一次在场排序仍见完整 6 票。原生试装缓存前后哈希在各次比较中相同。证据见 集中 A 的 14 个实际报价快照（归档 `RUN_20261202_035000_continuous-certificate/simulation/worlds-01/concentrated/A/stage.json`） 和 集中 AB 的实际报价快照（归档 `RUN_20261202_035000_continuous-certificate/simulation/worlds-01/concentrated/AB/stage.json`）。

| 集中带 | 沈阳实际承运 | 离场秒与返场秒 |
| --- | --- | --- |
| 原生 | V3-02 全 6 票、8 件，费用 7,400 元 | 152,370 / 325,170 |
| A | V3-01 第一次原生开装 5 票、6 件，费用 5,700 元 | 152,310 / 325,110 |
| A 的剩余票 | V3-02 第 151,500 秒重新被叫，另运 1 票、2 件，费用 7,400 元 | 153,990 / 326,790 |
| AB | V3-01 第 151,500 秒实际开装全 6 票、8 件，费用 5,700 元 | 152,370 / 325,170 |

A 的在场报价仍显示 6 票，实际 S1 独立重排、原生加装后只保 5 票。五票提前 60 秒，余下一票晚 1,620 秒，其他票不变。AB 在同车真实开装的原生加装后补入这张已就绪票，保持原 5 票并使整组通过原有经济门、原有资源、时限和布局审核，原来 6 票各自仍同秒离场。在另一条均摊带，两车型原报价都覆盖全部 4 票，本轮未改变菜单或装车。证据见 A 原车次（归档 `RUN_20261202_035000_continuous-certificate/simulation/worlds-01/concentrated/A/trips.csv`）、A 逐票差值（归档 `RUN_20261202_035000_continuous-certificate/simulation/worlds-01/concentrated/A/per-ticket-diff.json`） 和 AB 运货、装载与实际返场（归档 `RUN_20261202_035000_continuous-certificate/simulation/worlds-01/concentrated/AB/target-layout.json`）。

## 严格源证书与实测预算

集中带报价证书实际构造一次，墙钟 2.965 毫秒。两个新臂共 28 次适用报价，其中 27 次按同一公开货单及车型复用证书。AB 实际开装重新从当前输入构造一次，墙钟 3.473 毫秒。两次处理器计时均记录为 0，低于本机计数粒度。开装原生合法化另计处理器 78.125 毫秒、墙钟 71.081 毫秒。证据见 重复使用的单一公开构造原件（归档 `RUN_20261202_035000_continuous-certificate/simulation/worlds-01/concentrated/offer-certificate-index.json`） 和 AB 实装预算、原生经营与时限（归档 `RUN_20261202_035000_continuous-certificate/simulation/worlds-01/concentrated/AB/stage.json`）。

三个世界按 R24 原始／规范坐标双检查取得全量派生几何证书。集中 AB 的 8 件目标货物源坐标已原样通过严格几何裁判和原生有序检查，全量原证入口报 `WORLD_EVENT_JOIN_MISMATCH`，原因是这 8 条摆位的内层缺少重复车号。原始外层装载事件含具名车辆、车次和装序。只读派生逐件联结原订单、车次表、叫车、到场、开装、发车及返场，补齐缺失标签后通过同一套全量证书。独立审查从原件定位相同八行，并确认五个错误输入负控均被拒绝。原始事件、坐标和失败原件均保留。证据见 AB 原始全量证书（归档 `RUN_20261202_035000_continuous-certificate/simulation/worlds-01/concentrated/AB/strict-numeric-recheck.json`）、只读派生全量证书及逐源哈希（归档 `RUN_20261202_035000_continuous-certificate/simulation/AB-identity-derived-recheck.json`） 和 独立派生复算（归档 `RUN_20261202_035000_continuous-certificate/reviewer/derived-manifest.json`）。

本批仅沿用 R28 已揭晓的两个场景。AB 达到了预登记的后验门槛，可以进入另行预登记的留出评估。现场普适性仍无证据。原生和仅修开装沿用原件。无开发世界，唯一正式运行四次，无追加或重跑。证据见 冻结合约（归档 `RUN_20261202_035000_continuous-certificate/simulation/freeze.json`）、独立放行（归档 `RUN_20261202_035000_continuous-certificate/reviewer/pre-run-release.json`）、研究负责方会签（归档 `RUN_20261202_035000_continuous-certificate/pi/pre-run-release.json`） 及 正式过程退出记录（归档 `RUN_20261202_035000_continuous-certificate/simulation/execution-01.txt`）。
