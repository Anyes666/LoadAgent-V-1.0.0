# 业务模型v1规则与参数登记

版本：loadagent-business-model-catalog-v1，revision=1，2026-10-29；状态：评审稿。

登记源为rule-registry-v1.json和parameter-evidence-v1.json；CSV与docs/business下两份说明由同源记录生成。当前产品不读取这些登记源。业务解释入口为[规则注册表](../../../docs/business/配载规则注册表-v1.md)及[参数证据表](../../../docs/business/配载参数证据表-v1.md)。

## 字段与校验

- 规则：唯一ID、名称、环节、适用路径、实现状态、输入、判定、失败处理、例外、参数ID、出处及三类判定案例。原生R001–R014、B001–B005保留身份；新增G/C/M/E/S1仅作登记编号。
- 参数：唯一ID、值、单位、状态、证据类型、适用范围、统计口径、来源、补充方式和负责角色。CONFIRMED只确认来源值；CODE_DEFAULT、CONFIG_SNAPSHOT、ENTERPRISE_COHORT_STATISTIC分别解释。
- 待补值一律为JSON null、CSV空白。0只在来源确实为零时使用。说明假设标ESTIMATED和ILLUSTRATIVE_ASSUMPTION。
- 案例状态DESCRIBED_CASE表示业务文字案例；实际原函数核验结果单独写入本轮验证记录，不从文字案例数量推算通过测试数。
- 校验拒绝未知版本、重复ID、无单位、未知状态、待补却填值、引用不存在参数、来源缺失、代码符号或锚点失效、CSV与JSON不一致。失败写明条目及原因，修正后再生成，不静默补默认。

## 来源与更新

仓内代码来源按相对路径、符号/锚点和快照哈希登记。企业聚合证据和运行配置按逻辑资产名登记；校验显式传入外层项目根，从本地只读检查，缺失则报告SOURCE_UNAVAILABLE。数值更新记录日期、修订号、口径和来源；已保存研究或历史归档继续按各自身份读取。

维护时从本轮artifacts/business-model-registry下的build_registry.py同步生成JSON、CSV和Markdown，核对verify_registry.py的结果。未来引入字段或范围含义变化时升版本；仅增加同义可选说明时升revision。接入运行引擎前，另行明确输入覆盖、默认、错误及旧输入兼容，并运行真实调用路径验证。
