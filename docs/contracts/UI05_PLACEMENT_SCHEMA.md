# UI05 Placement契约 v1

查询必须绑定dataset_id、key(Run或已有预览)、vehicle_id。Run输入用warehouse_api.context校验不可变快照哈希；模型dataset/input_sha必须匹配。

| 原字段 | 语义 |
|---|---|
| physical_id / record_id | 独立物理件 / 输入货物记录 |
| vehicle_id | 原算法内部车辆ID，经保存的车辆loads映射到业务车辆 |
| ref | 原geometry_versions引用，原记录必须可逐字段核对 |
| x,y,z | 厘米，车厢内箱体最小角，后门为X=0，向前为+X，宽+Y，高+Z |
| dim_x,dim_y,dim_z | 已朝向变换后的轴对齐外包尺寸，厘米 |
| orientation | 0=LWH,1=WLH,2=LHW,3=HLW,4=WHL,5=HWL；不是角度，不二次旋转 |
| load_seq | 全车逐件序号，与装车账本核对 |
| start,end | 已保存规划仿真事件时间，秒级北京时间 |

API提供米制最小角及中心点：scene=(x+dx/2,z+dz/2,y+dy/2)/100，渲染Y朝上；几何缩放=(dx,dz,dy)/100。序号仅控制可见性，slot/货架位置不参与转换。

每件需有限正尺寸、有限非负坐标、车内边界、唯一物理ID和序号、原引用、货物关联。基础重叠诊断独立报告，不替代全部业务安全后检。坐标契约或几何校验失败退为顺序展示，不补位置。未知能力/尺寸/时间保持空值。统计仅在所有已展示件对应属性明确时给出合计。

车辆身份补充：几何结果为内部SPEC ID，账本为`专线/业务车辆ID`（calendar_operations.py中count=1规则）。分别核对几何引用和源账本，不直接比较不同身份空间的ID。逐件时间读取action.at/started_at并核对保存loads，未提供时保持空值。
