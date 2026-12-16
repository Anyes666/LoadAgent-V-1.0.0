# 如何运行与核验这条分支

[研究导航](README.md) · [下一步](next.md) · [依据与批次](../临沂专线货源与采购边界_LY-SCALE-1.0/03_证据与复现.md)

本页以 2026-12-16 的 Windows 本机检验为准。所有命令均从本分支根目录运行。默认不连接业务数据库、不启动工作台、不提交仿真任务。

```powershell
git clone --single-branch --branch codex/linyi-simulation-and-business-baseline https://github.com/Anyes666/LoadAgent-V-1.0.0.git
Set-Location -LiteralPath LoadAgent-V-1.0.0
```

仓库需要访问权限。已有本地工作副本时也可以单独下载分支 ZIP 并解压，避免把研究文件与正在编辑的主线混在一起。

## 不需要企业数据的三种入口

### 1. 直接看三维设备交接

双击[设备交接三维联调.html](../../../experiments/linyi_demo/offline/设备交接三维联调.html)，使用支持 WebGL 2 的桌面浏览器。先选「正常班次」的龙门接货，再切换「固定复核未通过」。后者的完成交接数从正常情景的 40 票降至 24 票。进入「模型核验」可重算 9 个情景。在「作业台账」切换票、托和车次，核对等待与作业记录。

[可编辑 AnyLogic 工程](../../../experiments/linyi_demo/anylogic/LinyiAutomatedHub.alp)为 8.9.10 个人学习版格式，带 `Simulation`、`HandoffDetail`、`Audit` 三个实验入口。模型自带教学输入。历史原生摘要用于交叉对照。本版调整了一个未使用的站点名称，检查过内嵌数据、工程摘要与浏览器结果，本次没有在 AnyLogic 中重新运行这份变体。工程、输入、HTML 和历史版本的哈希见[教学说明](../../../experiments/linyi_demo/README.md)。

### 2. 只用 Python 标准库核算

```powershell
python -B -S -X utf8 -m experiments.linyi_public_case
python -B -S -X utf8 -m experiments.linyi_public_case.reconcile
python -B -S -X utf8 -m experiments.linyi_public_case.reconcile --extra-fen 316
python -B -S -X utf8 -m unittest discover -s tests -p "test_linyi_public*.py" -v
```

第一个命令按人工两票算出单车毛利 3,500 元、公司增量 −300 元。第二个按封存[聚合值](../../../experiments/linyi_public_case/aggregate.json)交叉核对 12 条线和全量总账，条件结余 130,249.25 元。第三个给 41,334 票各增加 3.16 元费用，结果为 −366.19 元。最后一个命令执行 9 个测试。`-S` 关闭第三方站点包加载。

### 3. 从源码重建教学页

```powershell
npm ci --ignore-scripts --no-audit --no-fund
node experiments/linyi_demo/build.mjs
node --test tests/test_linyi_demo.mjs
```

首次准备依赖需要 npm 缓存或网络。构建在 `exports/linyi_demo/build-*` 新建独立目录，不覆盖已提交的页面。以 [build.mjs](../../../experiments/linyi_demo/build.mjs) 为入口，从教学场景、几何和现有三维部件生成页面，逐个重算 9 个账本。可选的浏览器自动检查使用 Playwright 和现有 Chrome，按安装位置替换下方路径。

```powershell
python -B -X utf8 experiments/linyi_demo/check_browser.py --chrome "C:/Program Files/Google/Chrome/Application/chrome.exe"
```

## 本机实际验证范围

| 检查 | 结果 | 解释 |
| --- | --- | --- |
| 教学产物 | 重建的 HTML 与分支所附文件摘要一致 | 仅使用合成数据。教学页独立于日常端口和原生程序 |
| 教学账本 | 9/9 个摘要一致，共 93,564 段运动 | 对比历史原生台账。历史 11,045 个承托样本仅覆盖正常班次 |
| 浏览器 | 断网跑完 21 个片段，9 个情景导出与摘要一致 | 仿真和核验两页各测 3 个宽度，另查龙门接触、锁止及桥板读数。没有实机测量 |
| 原有工作台构建 | `npm run build` 通过 | TypeScript、Vite 和离线查看器构建完成。保留已有大于 500 kB 的分块提示，未改默认调度 |
| 临沂 Node 测试 | 59 项通过 | 包含 71 个半毫米标高接触点的矩阵回读。没有用画面目测代替数值核对 |
| 临沂 Python 测试，未挂档案 | 2,111 项通过，19 项显式跳过，342 个子测试通过 | 19 项需历史档案。其余使用随附构造输入、汇总及本机工具链 |
| 临沂 Python 测试，已挂档案 | 2,130 项和 342 个子测试通过 | 同一套测试加只读历史输入。两行结果有重叠，不应相加 |
| 本轮受控企业扩展包 | 技术复算通过，经营验收未通过 | 单独解压后核对 18 份输入、14 份计算结果、26 表共 10,487 行、4 图和离线页。该包不在 Git 中 |

### 完整测试命令与环境

```powershell
npm run build
$cases = Get-ChildItem -Path tests -Filter 'test_linyi*.mjs' -File | Sort-Object Name | ForEach-Object { $_.FullName }
node --test @cases
python -B -X utf8 -m pytest -p no:cacheprovider -q -rs --tb=short tests --ignore=tests/fixtures --confcutdir=tests -o "python_files=test_linyi*.py"
```

- 本机为 Python 3.10.11、Node.js 24.18.0、npm 11.16.0、Vite 8.2.0、JDK 17.0.19、Chrome 161.0.8212.0。Node 依赖以根目录锁文件为准。
- 本机 Python 环境含 pytest 9.1.1、lxml 6.1.0、openpyxl 3.1.5、Playwright 1.60.0、beautifulsoup4 4.14.3、markdown2 2.5.5、Matplotlib 3.9.4、NumPy 2.2.6、psutil 7.2.2、PyArrow 24.0.0。这里列的是验证环境，前两种轻量入口无需这些第三方包。
- 部分跨语言小例用 `java`、`javac` 和本地 Maven 仓库的 Jackson annotations、core、databind 2.15.4。整仓事件驱动测试还读取 [ple.py](../../../experiments/linyi_warehouse/ple.py) 指定安装目录的 Jackson 库，目录缺失会多出跳过项。编译测试不会启动 AnyLogic。
- 受控测试中 `LY_RESEARCH_ARCHIVE` 指向持有历史档案的工作台根目录，`LY_AUTOMATION_NATIVE` 指向已核验的原生 Audit 输出目录。对原版场景按其原始摘要核验。无权访问时保留跳过状态。构造样例与历史回执分别断言，不能互相替换。
- 测试只覆盖临沂研究及相关入口，未运行全仓库其他领域的回归，未重启服务或部署。研究阶段的产物也没有注册成日常调度策略。

## 档案边界

本分支不存企业工作簿、人员联系方式、私有映射、逐票还原表、运行数据库、带企业明细的回放或受控交付 ZIP。仅用 Git 中的资料可重建教学页面、核对汇总与算法单元，不能重跑企业逐票结果。持有受控交付件时，按[复算方法](../临沂专线货源与采购边界_LY-SCALE-1.0/03_证据与复现.md)运行 `verify_release.py`。技术通过、经营未通过、禁止实车放行分别对应 `technical=PASS`、`business=NO_GO` 和 `release=false`。

`experiments` 内有五份给打包程序读取的 Markdown 源模板。`linyi_calibration/start.md`、`linyi_warehouse/使用说明.md`、`linyi_operations/study.md`、`linyi_service/study.md` 和 `linyi_service/handbook.md` 中的相对链接以生成后的交付目录为基准。阅读这条分支请从[研究导航](README.md)开始。
