# UI05 数据审计 · 2026-11-05

P0只读检查完成后进入实施。审计对象是独立工作台8611/8612及已保存Run，无算法执行。

当前演示Run `RUN-6fc2a100e1a6`，Dataset `DS-76ae80d79402`，策略S1：3条货物记录、3单、17件、17个车厢放置记录，车辆V0001。输入为合成演示数据。

车辆车型名称6.8米；明确输入的内部尺寸6×3×1m、载重10000kg、有效容积18m³。外部长度未提供。到场来自输入；装车开始、逐件完成、装车完成和离场来自已保存calendar_operations仿真账本，属于规划/仿真时间。

货物C0001/2/3的原序号分别为[6,9,10,11,12,13,14,15,16,17]、[1,3,4,7,8]、[2,5]，由原记录重新读取。单件10kg，尺寸1m³，来源synthetic。运单和前导零订单均保存。

Placement包含x/y/z、dim_x/y/z、orientation、load_seq、physical_id、record_id、vehicle_id、ref。无原生Placement ID，展示层使用绑定Dataset/Run/车辆/物理件/引用的稳定派生编号。业务车辆V0001与内部SPEC车辆通过原业务车辆loads及装车账本关联，不能直接按车型匹配。

坐标可靠性依据：原packing/block_space_packing.py输出厘米与边界，packing/loading_sequence.py确认后门X=0，domain/rules/unload_geometry.py定义箱体边界。原calendar_plan.py将内部尺寸米转换为厘米；源文件5项哈希均与保存结果身份一致。缺失或不匹配的坐标/生产契约采用顺序模式。

企业9223票数据只有货物，保持无车辆空状态。当前运行快照和全部原始Placement只读。原工程与源码worktree已有未提交改动，保留原状；独立工作台未设置Git仓库。

基线文件及源码哈希见 `acceptance/UI05_20261105_021250/baseline.json`。
