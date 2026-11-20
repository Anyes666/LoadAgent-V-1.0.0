# 唯一货位与空间坐标规范

任务：SHOWCASE-UI02-P0-R2　日期：2026-11-05　修订：P0-R2

状态：设计定稿，提交用户审核；P1代码实施尚未授权。

## 1. 身份与版本

布局版本建议`panoramic-warehouse-v2-r2`，回放版本建议`panoramic-replay-v2-r2`，提交审核后启用。完整主键是(layout_version, source_input_sha, cargo_id / rack_id / slot_id)，不复用旧R编号的身份空间。

源数据集`DS-253620cd6609`，输入文件SHA256：`916d5479cfd45b9ecf2b19dfbd9291619d61d2d29ac90a51a00ad26ff9fab53e`。9,223条唯一货物、189,661件、四条专线；本次读取现有数据集，不重新生成输入。

| 对象 | 约束 |
|---|---|
| WarehouseLayout | id、version、米制边界、参数SHA、布局内容SHA |
| Rack | layout_id+rack_id唯一，外廓、层位、格位尺寸 |
| Slot | layout_id+slot_id唯一，rack、bay、level、承载面、放置锚点 |
| CargoLocation | replay_id+cargo_id唯一；replay_id+slot_id唯一；保留order_id |
| ForkliftServicePoint | rack+bay唯一；底盘锚点、朝向、进出通道边 |
| AisleNetwork | 版本化节点/边、长度、通行方向、占用资源和障碍余量 |

planned_slot是计划位置，arrival前不占用库存；到场后至上架前仍是计划位置，完成放置后才变occupied。未来货物搜索可显示目标货位轮廓及“待到场”。

## 2. 从序号到坐标

对稳定排序后的记录序号i（0起）：rack=floor(i/30)，r=floor(rack/22)，c=rack%22，bay=floor((i%30)/3)，level=i%3。物理位置由下式直接生成，禁止i%180循环。

```text
rack_id = R + zero_pad(rack+1,3)
slot_id = rack_id + '-B' + zero_pad(bay+1,2) + '-L' + (level+1)
x = x_min(c) + 1.325
z = z_min(r) + 0.65 + 1.30*bay
support_y = 0.80 + 2.10*level
pallet_bottom_y = support_y
pallet_center_y = support_y + 0.075
cargo_bottom_y = support_y + 0.150
cargo_center_y = support_y + 0.675
service_point = (x_max(c)+1.20, 0, z)
```

Y向上。货物位置保存中心锚点；叉车、托盘和承载面各用明确锚点，不把货架坐标当车厢Placement。承载板厚0.08m，板中心=承载面-0.04m。

[层位剖面图](assets/ui02-p0-r2/07_slot_elevation.svg)

## 3. 展示包络与接触关系

每记录一个统一聚合代理：货物(X,Y,Z)=(1.70,1.05,1.05)m；托盘=(1.80,0.15,1.20)m。代理用于识别记录，详情显示真实件数、原输入重量/体积和“模拟生成尺寸”；代理外廓不用于推算企业货架容量或原算法装载可行性。

1.3m格距为托盘Z向留0.10m总间隙。架两侧立柱/端框占用范围在X边缘0.10m内，跨梁位于格边/承载板下方。承载面与托盘底接触为允许接触；货物、托盘或梁体内部体积相交为碰撞。梁、立柱和货叉必须按细分几何检查，不能把整个货架实体AABB当实心障碍用于已上架货物检测。

底盘规划包络长1.60m、宽1.20m；架外服务点与底盘前端留0.40m间隙。近架采用朝西直线对位。至货位中心的前伸距离2.525m，以1.50m携货锚点加1.025m虚拟伸缩行程实现；此为可视化机构设计参数。P1先验证满伸展、托盘叉孔和不同层位的扫掠，若模型无法容纳，停止该阶段并修改设计版本，不将底盘移入货架。

## 4. 本次货位样例

| 货物ID | 唯一货位 | 货物中心(X,Y,Z)m | 叉车服务点m |
|---|---|---|---|
| SIM27D-C000001 | R001-B01-L1 | (13.325, 1.475, 32.650) | (15.850, 0, 32.650) |
| SIM27D-C064611 | R088-B01-L2 | (196.975, 3.575, 89.650) | (199.500, 0, 89.650) |
| SIM27D-C000036 | R088-B01-L3 | (196.975, 5.675, 89.650) | (199.500, 0, 89.650) |
| SIM27D-C064554 | R161-B09-L3 | (65.225, 5.675, 178.050) | (67.750, 0, 178.050) |
| SIM27D-C000041 | R161-B10-L1 | (65.225, 1.475, 179.350) | (67.750, 0, 179.350) |
| SIM27D-C064596 | R246-B09-L1 | (39.275, 1.475, 254.050) | (41.800, 0, 254.050) |
| SIM27D-C000050 | R246-B09-L2 | (39.275, 3.575, 254.050) | (41.800, 0, 254.050) |
| SIM27D-C064609 | R308-B05-L1 | (196.975, 1.475, 286.850) | (199.500, 0, 286.850) |

## 5. 自动检查方法与P0结果

数值计算覆盖全部9,240位、9,223条记录和全路网。几何计算容差1e-7m用于浮点误差；货位ID和整数毫米级规范坐标仍必须严格唯一。

| 设计计算项 | 结果 |
|---|---:|
| unique_cargo_ids | 9,223 |
| unique_assigned_slots | 9,223 |
| unique_assigned_coordinates | 9,223 |
| unique_all_slot_coordinates | 9,240 |
| rack_overlap_pairs | 0 |
| cargo_overlap_pairs | 0 |
| pallet_support_containment_failures | 0 |
| graph_nodes | 6,648 |
| graph_edges | 6,955 |
| graph_reachable_nodes | 6,648 |
| unreachable_slot_service_points | 0 |
| chassis_centerline_obstacle_edges | 0 |

校核范围：货架AABB全配对；单架所有货物代理AABB配对并结合架间间距；托盘/货物支撑关系及架内安全边界；全部路网边对货架障碍做0.8m底盘中心线包络膨胀检查；从取货口BFS覆盖全部节点，全部货位服务点可达。货架均处建筑边界内，横纵中心通道不穿架。

映射摘要SHA256（cargo_id|slot_id，稳定顺序换行）：`db8e0ff2914b73a34ea164275b3826c293e02ea5603ac4c43e4e600c7fc561c9`。

## 6. P1必须补齐的空间检查

- 单元：相同输入打乱数组后映射一致；首尾、专线边界、17空位、重复ID/超容量错误。
- 静态几何：实际梁、柱、托盘和货物体积相交为0；支撑接触正确，全部货物底面落在承载面上。
- 路径：所有服务位路径存在，底盘/货载/货叉分阶段扫掠与墙、架、设施相交为0；对位中的目标货位合法插入单独建模。
- 动态：同设备任务无重叠，两设备运动包络/预约资源无时间冲突；等待和逆向拖动后位置一致。

P0已完成的是设计坐标、代理包络与路网数值校核。实际模型扫掠、交通预约和浏览器拾取尚未实施。

原始聚合结果：[design_calculation_results.json](assets/ui02-p0-r2/design_calculation_results.json)。
