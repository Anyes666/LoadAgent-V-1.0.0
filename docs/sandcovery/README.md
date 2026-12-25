# Sandcovery 合成调度实验

先用一组订单跑通「生成 → 五种叫车策略 → 独立校验 → 费用和时效配对」。批次数据、统计截止点与覆盖缺口见[结果快照](results/README.md)。这些实验使用四方向合成订单和仿真报价，只能说明给定条件下的表现。没有在工作台切换默认策略。

## 在克隆目录离线复算

从仓库根目录运行。仅核对输入时使用 Python 3.10 或 3.11 标准库即可。完整回放需要 Git 克隆、干净的 22 个引擎及校验源文件、预先装好[仓库依赖](../../requirements.txt)的 Python 环境和至少 5 GiB 可用磁盘空间（批跑程序的保护阈值）。本地回放不启动工作台，不读取业务库或访问云端。

```sh
python -B -X utf8 experiments/sandcovery/offline.py --input-only
python -B -X utf8 -m unittest discover -s tests -p "test_sandcovery*.py"
python -B -X utf8 experiments/sandcovery/offline.py
```

最后一条只跑第 108040 组，单进程逐个求解和校验五种策略。成功时依次打印五行策略名和 `PASS`。默认使用临时目录。如需保留证据，将最后一条改为以下命令，每次换用新目录。

```sh
python -B -X utf8 experiments/sandcovery/offline.py --out artifacts/sandcovery/local_108040
```

- `sources.json` 记录源文件及有效版本的 SHA-256。引擎来自当前克隆，打包时清空旧单车型报价，实际按 [fleet.py](../../warehouse_execution/competition_docks/economic_20h/fleet.py) 的四车型仿真运价结算。若源文件出现未提交改动，`freeze.sources()` 会中止。可在干净克隆中核对基线，保留自己的开发改动。
- `out/run.json` 和 `out/index.jsonl` 记录参数、执行状态与归档指纹。`out/case_0108040.tgz` 包含唯一输入 `orders.json`、五份 `check.json` 和对应 `world/` 下的逐票发车、试装、费用与事件证据。若求解或验收失败，检查包内相应策略的 `solve.log`、`audit.log` 与 `failure.log`。本地生成的原始日志、摘要和归档可能含本机路径，仅供本地核验。
- `records/case_0108040.json` 是核验后的摘要，`results.csv` 和 `实验进展.md` 为按策略配对的结果。输入指纹或指标不一致时回放返回非零状态。计时、路径及整个压缩包的哈希不要求跨环境一致。

### 用第 108040 组对账

[参考值](../../tests/fixtures/sandcovery/108040.json)取自时效保护批次的同组五行结果。种子 `202612348040`，分层 `oa27_09`，一日双高峰，四条线路各 30 票，共 120 票、190 个装载单元。输入 SHA-256 为 `6fc81753c2eb40503e0086e05df38ab68011e2dbbd08d7b1ea53d9a07166a169`。这组用于查错，不能用来选定策略。

|策略|暂缓次数|发车数|含期末等待费（元）|去期末等待费后相对基线（元）|相对晚发超过 6 小时（票）|
|---|---:|---:|---:|---:|---:|
|near_start|0|9|149,647|0|0|
|guard|39|9|83,180|−2,507|5|
|cover80|0|9|149,647|0|0|
|limit30|24|10|96,337|+10,650|6|
|residual|0|9|149,647|0|0|

基线包含 63,960 元期末等待费，扣除后为 85,687 元。若只看含期末费用的总额，会把 `limit30` 多出的 10,650 元误读成降费。五种策略都在就绪后 24 小时内发完，但 `guard` 仍有 5 票比原策略晚发超过 6 小时。

## 实验设计与业务语义

[synthetic.py](../../experiments/sandcovery/synthetic.py) 的 `generate(index, study=True)` 仅用整数编号和固定公式生成数据。每组使用独立的 `random.Random(202612240000 + index)`，按就绪秒数、订单号排序，所有策略共用同一输入。票含开单与就绪时刻、方向、件数、毛重、体积、收入及装载单元清单。单元含几何尺寸、重量、包装、易碎、堆叠、承重和卸货顺序。每票整票同车。

- 兰州、哈尔滨、沈阳于洪、长春各有固定月台，仓内有 8 台叉车、白班 4 组和夜班 2 组作业人员、52 个暂存位。不同线路在相同时间轴上作业。货量按 1∶1∶1∶1、4∶2∶1∶1 或 7∶1∶1∶1 分配，主方向轮换，逐线向下取整。
- 编号 0–3 是经营门槛探针。自 4 起，27 层三水平正交设计轮换票量、到货天数、轻重货结构、入库节奏、方向偏斜、收入、卸货顺序、多单元概率和堆叠条件。入库有分散、同步双高峰和分方向错峰。多单元概率为 12%、32%、60%，可堆叠概率为 85%、55%、20%。收入按重量或体积占比中较大者分摊参考报价与贡献门槛之和，再乘收入水平和随机系数。
- 时效主样本从 108004 开始。偶数组到货 1–3 天，计划 120、360 或 720 票。奇数组到货 21 天，计划 840、1,344 或 1,848 票。部分偏斜组只有 1,342 或 1,845 票，汇总使用实际票数。不同周期的货量和方向也会改变，跨周期差异不能单独归因于到货天数。

### 五种叫车策略

[worker.py](../../experiments/sandcovery/worker.py) 复制 [shared_sim.py](../../warehouse_execution/competition_docks/economic_20h/shared_sim.py)，在确认新叫车之前加入候选判断。各臂保留 `S1_BATCH_V2`、`ECONOMIC_20H_V1`、`UNLIMITED_SOCIAL` 和 `near_start` 叫车模式。看 `arm` 列区分策略。所有重叠都按同一方向试装的订单号集合计算。

|arm|何时叫车或暂缓|
|---|---|
|near_start|基线。最优可行报价需要新车，且同线已就绪量达到 30 票、46 个装载单元、最老票已等 10 小时或距截止不超过 3 小时，满足任一条件即可叫车。|
|guard|任一在场或已叫未到的可行旧车与新车试装票重叠，就暂缓本次叫车。|
|cover80|同一辆可行旧车覆盖新车试装票数至少 80% 才暂缓。|
|limit30|出现重叠时，按方向和最老待运票记录首次暂缓时间。满 30 分钟不再为该票拦截。|
|residual|要求已叫未到的旧车有重叠且覆盖最老票，试装达到 24 票或 36 个装载单元，移除旧车试装票后剩余已到货物对所有车型都未过叫车经营门槛。沿用 30 分钟上限。|

暂缓次数包括同一需求被反复判断的次数。30 分钟约束的是拦截逻辑，个别订单相对基线可能晚发数小时。

共同规则包括 30 分钟叫车响应、23 天仿真截止和整票三维安全复核。经营放行要求重量或体积利用率达到 50%，且贡献不低于 3,000 元，或触发最老票 20 小时服务条件。开装另有 24 票、36 个单元、容量占比 80% 或最长等待 12 小时等触发条件。等待费前 30 分钟免费，之后每小时 120 元。补货使用 OR-Tools CP-SAT，单线程、种子 0、确定性时间上限 0.15，该上限不等同于墙钟秒数。历史环境为 Python 3.11.18、OR-Tools 9.8.3296、NumPy 2.2.6、pandas 2.3.3，线程环境变量见 [provision.py](../../experiments/sandcovery/provision.py) 的 `BUILD`。

## 从结果快照复算统计

[report.py](../../experiments/sandcovery/report.py) 处理早期叫车时机与补货排序批次。早期四臂为 `near_start`、`batch`、`immediate`、`density`，随后追加 `guard`。[compare2.py](../../experiments/sandcovery/compare2.py) 处理上面的时效五臂。两者从已签收的 `records/` 生成对应的 `results.csv`，请勿对只有 CSV 的快照目录执行这两个脚本，以免写出空表。

只需复算时效完整循环时，以下命令使用标准库，将 [service.csv.gz](results/service.csv.gz) 解压到新的独立目录，再执行 [balanced.py](../../experiments/sandcovery/balanced.py)。无需重跑仿真，目录已存在时请换一个名字。

```sh
python -B -X utf8 -c "import gzip,shutil,pathlib as p; d=p.Path('artifacts/sandcovery/recheck_service'); d.mkdir(parents=True,exist_ok=False); src=gzip.open('docs/sandcovery/results/service.csv.gz','rb'); dst=(d/'results.csv').open('xb'); shutil.copyfileobj(src,dst); dst.close(); src.close()"
python -B -X utf8 experiments/sandcovery/balanced.py artifacts/sandcovery/recheck_service
```

核对 `balanced.json` 的输入指纹和完整循环数量，再用 `balanced.csv` 对照快照。生成的 `完整循环.md` 还含原批次导航链接，单独复算时可直接查看本目录内的两张表和统计摘要。

1. 仅纳入 `sample=main`、同组五臂齐全且输入指纹一致的组。失败、未回收、历史复测都不补零。每 27,000 个编号为一段，每 54 组构成完整循环，含短期与连续到货各 27 层，分别为 10,800 和 36,273 票。每段前两个循环作探索，后续种子单独复验。该划分在看到初期数据后确定，缺组的循环整轮排除。
2. 各差值按候选减基线。金额单位为分，含期末费用为运输费加车辆等待费。去期末费用只扣除截止时仍在场的车辆等待费。元/票差值为 `sum(delta_cost_ex_cutoff_cents) / 100 / sum(orders)`，负值代表仿真降费。积压票未来履约成本未计入。
3. 就绪至发车按 48 小时截尾，未发计 48 小时。平均分钟差为 `sum(delta_total_seconds) / 60 / sum(orders)`。24/48 小时内发车均含端点。相对晚发只比较双方都发车的订单，按严格超过 2 或 6 小时计数。单列 `unpaired`，若计算配对票中的晚发率，用 `sum(orders) - sum(unpaired)` 作分母，并标明口径。
4. 先查未发票数、晚发尾部与费用差反号，再判断候选是否值得扩展实验。只在同周期、同批次、相同输入下比较。按策略分别汇总，唯一订单数不能重复累加五遍。

## 继续开发与云端边界

新增候选优先从 `worker.guard_candidate` 和 [策略边界测试](../../tests/test_sandcovery_service.py) 入手，保留原基线。新实验另建版本，同时更新策略列表、回收验收、逐组表和分层汇总，记录实际源码、订单指纹和种子。不要覆盖历史夹具来消除差异。

**云端运行可能消耗额度或产生费用。** 克隆后不需要登录云平台。`campaign.py`、`recover_service.py`、`control.py`、`collect.py`、`provision.py` 用于理解当时的调度与回收流程。控制器的进程锁依赖 Windows，远端使用 Linux 和 Docker。当前副本默认禁止调用云端命令行工具，创建计划使用已到期占位值。历史批次目录名、节点序号、规格与哈希仅用于解释原始实验。仓库不分发登录状态、控制器私有配置、实例标识或节点日志。

如要另开批次，先取得上传范围、运行规模和费用授权，另行核实当期额度、付款方、自动充值、资源期限和停止条件。重新审核白名单和镜像依赖，冻结源码、环境、运行清单及指纹，使用独立配置与输出目录。计算容器禁网不能阻止控制器联网、远端构建下载或主机继续计费。应先验证回收和停机流程，预留结果下载时间，并核实资源实际结束状态。
