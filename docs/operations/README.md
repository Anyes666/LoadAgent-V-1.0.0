# 临沂始发仓业务演练

克隆后，双击 [临沂28线业务演练.html](./临沂28线业务演练.html) 即可离线使用。在 GitHub 网页上请先下载 HTML 原文件再打开。所有样例和脚本已嵌入，无需启动日常工作台、安装依赖或连接业务库。刷新或切换示例会清空本页操作，需要留档时先导出。

## 跟一辆车走完一班

1. 先打开“28 线同步到货”。16 时全仓累计 875 票，东胜 69 票，福建 5 票。点两次“+30 分钟”后全仓累计 1,083 票。只有当前时刻已经齐备的货可以预约。
2. 切到“长春补货示例”，用 9.6 米车预约 30 票。点“齐货 +1 票”，推进到车，查看装序，核车、核货、核许可后确认开装。
3. 再加 1 票，推进至装完、封车和离场。16:56 发出 31 票，新来的 1 票留给下一车。交班时核对待齐、可配、预留、装封中、已发五类票数之和。
4. 切到“五线争台示例”，按队首顺序确认四辆车开装。封车阶段仍占月台，第五辆要等空台。改用空白演练可检查同方向不同交接站、不同货主、不同包装的队列是否分开。

[全过程与装车规则](../plans/LoadAgent_大创28条专线业务与装车规则_20261225.md) 包含角色分工、经营放行、时限、异常与待实证项。[28 线参数表](./28线参数表.csv) 便于查方向、候选标签、历史分组、模拟票量和车型报价。

## 数据与使用边界

- **LY-28-DEMO-1.0** 使用 28 个方向、46 个候选交接标签、4 个共享月台。25 个方向按 [21 天分时汇总](./分线时钟汇总.json) 构造一天到货，另 3 个方向在 16 时投放假设票。首日共 1,552 票。[另一时期的匹配统计](./口径核对.json) 只用于说明覆盖范围，未逐票跨年拼接。地名和 A、B 站是演练标签，不代表已确认的承运权或站址。
- [规则配置](../../tests/fixtures/linyi_lane_rules/28线规则.json) 保存汇总、报价和资源参数。[装车样例](../../tests/fixtures/linyi_lane_rules/演练装车样例.json) 由三类构造货物和四档车型生成，共 279 份固定布局。页面查表试装，无法据此推断其他包装的极限装载量。仿真收入、到车时间和报价均不能用于判断企业净利。
- [旧四线交互回放](./一票货怎么上车.html) 和 [早期方案](../plans/LoadAgent_大创多专线集货与装车_20261225.md) 解释预约重叠。旧对照按方向固定月台，4,002 票入模，运输和车辆等待费的模拟差额为 9,390 元。[三次同输入复算汇总](./四线复算汇总.json) 可核对费用和重叠次数。原始输入、逐票事件与私有映射不随仓提供，不能在此复算逐票结果或把旧差额套到 28 线。
- 独立页面没有切换日常工作台策略。28 线尚未做整月经营对照或现场验收。[页面验证记录](./页面验证.json) 来自原版演练，仅供复核基准。

## 修改和验证

从仓库根目录运行。重建 HTML 只用 Python 标准库，规则测试只用 Node.js 内置模块。两份输入缺失时会报错。默认读取仓内样例，测试时可用环境变量 `LOADAGENT_WALKTHROUGH` 指向包含两份同名 JSON 的独立目录。

```sh
node --test tests/linyi_lane_rules.test.mjs
python experiments/linyi_lane_rules/build.py --check
```

[13 项测试](../../tests/linyi_lane_rules.test.mjs) 覆盖预约排他、撤约、补位、跨班、月台、48 小时边界、分时投放和固定布局。[构建脚本](../../experiments/linyi_lane_rules/build.py) 的 `--check` 只比较产物字节。修改 [规则](../../experiments/linyi_lane_rules/rules.js)、[页面逻辑](../../experiments/linyi_lane_rules/app.js)、[模板](../../experiments/linyi_lane_rules/desk.html) 或配置后，用下列命令重新打包并再次运行上述两项检查。参数表是本版静态快照，改参数时须一并核对。

```sh
python experiments/linyi_lane_rules/build.py
```

如需重新核验装载几何，在已安装 [项目依赖](../../requirements.txt) 的 Python 环境中运行 [样例生成器](../../experiments/linyi_lane_rules/fixtures.py)。它调用仓内装载程序与 14 项检查，输出到一个尚不存在的文件。下例在临时目录中生成并比较三类货物、四档车型及全部布局。来源指纹 `sha256` 使用平台路径分隔符，跨系统时单独核对。

```python
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

with TemporaryDirectory() as tmp:
    dst = Path(tmp) / "plans.json"
    subprocess.run([sys.executable, "experiments/linyi_lane_rules/fixtures.py", str(dst)], check=True)
    generated = json.loads(dst.read_bytes())
    saved = json.loads(Path("tests/fixtures/linyi_lane_rules/演练装车样例.json").read_bytes())
    for key in ("goods", "trucks", "plans"):
        if generated[key] != saved[key]:
            raise ValueError(key)
    print("279 份装车布局与仓内样例一致")
```
