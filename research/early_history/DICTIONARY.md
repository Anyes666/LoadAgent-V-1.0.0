# 字段与计算口径

所有 CSV 为 UTF-8，首行字段名。只有 [synthetic_windows.csv](data/synthetic_windows.csv) 含逐窗样本，全部由示例生成。企业相关表仅有汇总统计。为减少可回查信息，剔除了省份分组、按日分组、逐票和逐窗口记录。带 `n` 的误差表只保留至少 100 个有效观测的组，未保留原始误差求和项，分数保留六位小数。样本数是记录数，不能证明观测独立。

## 特征、标签和覆盖

[开单版](config/booking_v1.json) 与 [入库扫描版](config/scan_v2.json) 分别定义可见时点，同一列名在不同版本对应不同事件。时间采用北京时间。历史为左开右闭区间 (t−h, t]，未来为 (t, t+h]，每 15 分钟取一次预测锚点。每天要求完整的 120 分钟历史和 60 分钟未来都在当天观测跨度内。

| 字段 | 含义 |
| --- | --- |
| `is_synthetic_event`、`day`、`split` | 示例中恒为 True、虚拟日序号 0—7、训练或测试分区。三者均不得作为预测特征 |
| `X_province_code` | 类别编码，按字符串读取。合成示例仅取字典前三个公开码，未参照实际地区分布 |
| `X_weekday`、`X_hour`、`X_minute`、`X_minutes_since_midnight` | 周一为 0，小时、分钟、距零点分钟数 |
| `X_hist_{h}m_*` | h 取 15、30、60、120，各 8 列。历史未归属票数跨所有区域计入，其他已观测量按区域统计 |
| `order_count`、`item_quantity`、`weight_kg`、`outer_volume_m3` | 分别为票、件、整票千克、整票外包装立方米。不得把整票重量或体积再次乘以件数 |
| `*_observed`、`*_missing_count` | 已知部分合计与缺失条数，票数无需缺失计数 |
| `y_{h}m_{metric}`、`mask_y_{h}m_{metric}` | h 取 15、30、60，四种量共 12 个标签及 12 个布尔掩码。缺该项时对应标签留空。未来窗口出现未归属票时所有区域在该时长下均无效 |

只将契约的 `feature_columns` 中 37 列送入模型。先用对应掩码筛选有效标签，再切分训练和评分数据。CSV 中的 False 要按布尔值解析，不能用非空字符串判断。零标签表示按覆盖假设未观测到该项新增量。

| data 下的文件 | 粒度与字段 |
| --- | --- |
| [coverage.csv](data/coverage.csv) | 每个时钟、分区、目标一行。windows 为该分区窗口总数，usable 为有效数。总数在各目标下重复 |
| [booking_v1_counts.csv](data/booking_v1_counts.csv) | 从开单版目标分布跨省相加。total_samples 为全量，usable_samples 等于 nonzero_samples 加 zero_samples |
| [booking_v1_time.csv](data/booking_v1_time.csv) | 7 月 27 天开单合并统计。按左闭右开的小时段计票，各组时长不同，比较每小时强度需除以时长 |

## 预测及估价指标

`target` 表示目标，`method` 为模型或规则，`subset` 的 all、nonzero、zero、peak 或 train_defined_peak 分别指总体、正值、零值、训练期各省正值第 90 百分位及以上。子集重叠，不能相加。分区标记 external_period 为开单版 4 月单日。低样本子集可能缺行。

- v1_candidate_scores 记录目标、候选名、损失、深度、学习率、计算设备、保留树数和验证指标。v1_validation_metrics 按方法列验证分数，v1_evaluation_metrics 用 split 列测试及跨期分数。model 为冻结候选。
- [v2_real_cv_scores](data/v2_real_cv_scores.csv) 和 [v2_augmentation_cv_scores](data/v2_augmentation_cv_scores.csv) 按 fold 列三折结果，对应 pooled 表按各折有效样本数合并。增强方案 none、half、full 分别为不增强、半池、全池，评分只用真实历史窗口。合并均方根误差等于各折均方根误差平方的样本量加权平均再开根。
- v2_historical_metrics 的 fold 存历史分区名。mean_real 为真实样本均值候选，mean_selected 为增强择优后的候选，本轮恰好相同。median_model 为按绝对误差选出的候选。v1_selected_model 为旧模型对照。
- `n` 为有效数。设 e 为预测减实值，MAE 为 |e| 均值，RMSE 为 e 平方均值开根，Bias 为 e 均值，单位随目标而定。WAPE 为绝对误差之和除以实值之和，分母为零时留空。百分比指标在误差文件中存比例值。
- v2_probability_cv_scores 给出各折到货概率。observed_positive_rate 为实际正值比例，mean_probability 为平均预测概率。Brier 是概率相对二元标签的均方误差，log_loss 为对数损失，均越小越好。
- tariff_evaluation 按 partition、rule 和 subset 分组。selected 为联合式，max_rule 为取大式。ordinary 是按规则排除特货和加急标记后的普通候选，未逐票人工认定。误差单位为元，median_actual_to_prediction 为实际与估算金额比值的中位数，within_20pct 是相对误差不超过 20% 的占比。

## S01 容量试验

parameters 按 P01 至 P34 保存当时的依据、状态和影响。sensitivity_design 是基准与 15 个单因素方案，波次数量为四次到场辆数，填充阈值用比例表示。comparison 含两个策略在统一候选、全范围、共同完成群体或全部车辆上的总体指标，差值为第二策略减先到先装，比例差以百分点计。受限时长以统一观察终点截尾，不能把未完成票当成已完成票。
