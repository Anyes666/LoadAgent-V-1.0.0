# 三日冻结轨迹迁移说明

**该输入用于开发补充诊断，原文件及其逐票迁移结果由受控本地保留。** 旧系统保存了 556 票、742 个 HU 的三日轨迹。其生成合同按历史星期、方向和小时的平均票量配置，再抽取历史分钟和开单至入库的时间差。旧批次还明确记录重量、件数、尺寸、易碎、承压为构造规格。可检验同一旧输入在新增交接模型中的行为，真实企业连续订单、实际网点签收和货损仍属未知。

| 证据 | 位置及说明 |
|---|---|
| 冻结输入 | 日常检出 `artifacts/cost-loading-experiment/RUN_20261121_001452_four-dock/inputs/3d.json`。受控源 SHA-256 为 `6314929ebcf62828125363fdd5939eee0cdd3d64b853a8c4a78bd78a8e42c2d2`。|
| 生成背景 | 日常检出 `artifacts/four-lane-task-plan/RUN_20261119_203104_6006/contract.json` 的 method、seed、limits 与 `artifacts/four-lane-dispatch-diagnosis/RUN_20261119_204553_e89a/调度装载与等待诊断.md` 第 9 行。三日与 21 天的来源口径须分别使用。|
| 适配实现 | `workbench/joint_research/historical.py` 的 `make_historical_world(path)` 仅识别该已知文件，身份不符时拒绝沿用既有来源声明。输入身份、规则版本及行业假设写入输出。|
| 已生成研究输入 | 隔离检出 `artifacts/joint-research/RUN_20261125_222234_joint/inputs/hybrid-three-day.json`。SHA-256 为 `37123e539f78681390fb195d02ecefbb4754a43dc77c76e9716bf2631d7e19bf`。保持在本地实验批次中。|

**保留字段。** 每票归属线路、原票内 HU 结构、内部件数、质量、三维外廓、禁压与顶部许用载荷、原卸货号均逐项保留。逐 HU 长宽高由米精确换算为整数毫米。使用原文件行序产生新订单和 HU 编号，原批次检查显示与旧编号无交集。源文件的内部件数与订单收入均不会转成 HU 履约分母或现金支出。

**共享假设。** 源有开单和可用秒数，无独立外部到场、处理完成和系统获知扫描。保存这两项原秒数，以旧可用秒数向上取整到下一整数分钟，作为无阻情况下的到场、可用和获知时刻。共享暂存阻塞导致的实际可用延后由共同执行引擎结算。四线各有三个原卸货序等级，按序映射为本线路三个单独的模拟服务网点，避免将原顺序 2、3 并成同站。目标网点 ID 是模拟代理，最终收货地未知。两段支路各为 50 分钟，首段为原模拟里程按 70 km/h 减去后两段。每票承诺时刻为旧可用分钟加到目标站总旅行时间和 600 分钟宽限。费用和车辆采用四线常态研究合同。未知拆分许可按整票处理，所有件保持旧算法的固定朝向；互斥货类缺资料，在这份构造普货样本中明确假定普通兼容组。构造物性与可见声明均标记 synthetic，真实物性已核实数为 0。

**验证。** 源与迁移输入逐票核对时刻、票内总量与质量。按十进制精确重算两份总外廓体积相等。新输入通过 J12-WORLD-1 校验，仓库内聚焦测试使用合成订单核对适配语义。复现命令从隔离检出根执行，指定新的独立输出路径即可；已有内容一致则原样保留。

```powershell
python -B -X utf8 -m unittest discover -s tests -p test_joint_historical.py -v
python -B -X utf8 -m workbench.joint_research.historical --source '<本地获准读取的三日冻结输入.json>' --output 'artifacts/joint-research/historical-local/hybrid-three-day.json'
```
