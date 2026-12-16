# 临沂整仓模型 LY-WH-1.0

> 本页中的历史批次和本地路径仅供档案定位，受控输入及交付物单独保管。可独立运行的内容见[分支指南](../../docs/research/linyi-simulation/README.md)。

本目录是独立的验证环境。固定输入来自一批企业登记运单，设备、成本口径和时间假设分别留痕。没有生产放行入口。入口使用本地文件，不占用工作台端口。

## 阅读和定位

- 研究报告及图表（本地 `docs/research/临沂整仓仿真_LY-WH-1.0/临沂零担整仓仿真与设备交接验收.md`）解释场景、节拍、时间分解和未通过的经营条件。
- [有效批次](release_inputs.json)列出本版证据。研究记录位于工作台内的 `artifacts/linyi_warehouse/<批次>`。完整动作与企业衍生台账在工作台外的 `企业数据/LoadAgent_临沂整仓仿真_DEV/<批次>`。按清单字段 private_output 定位。不要将受控文件提交到 Git，亦不要将带订单的 HTML 当作公开演示。
- [作业参数](scenario.json)、[专具参数](carriers.json)、[事件字段及锁区间](contract.md)、[原生实现](Hub.java.txt)和 [React 主入口](../../src/linyiWarehouse/main.tsx)说明模型如何工作。上次使用的完整源码按批次保存在 source 目录。当前工作区文件可能继续迭代。
- 直接使用受控交付目录内的 `临沂整仓仿真.html`，保留同级 `设备交接三维联调.html`。设备页看局部承托，整仓进度页看全体事件和资源。第二个页面使用合成教学输入。

## 本次运行链

以下命令在工作台根目录执行。批次名为本机只读父证据。再次运行会产生新目录。日常查看无需执行脚本。原生程序依赖现有 AnyLogic 8.9.10 个人学习版安装、随附 Java 运行环境及既有本地依赖，未要求升级。

```bash
python -B -X utf8 -m experiments.linyi_warehouse.gauges
python -B -X utf8 -m experiments.linyi_warehouse.relay RUN_20261215_081338_gauges
python -B -X utf8 -m experiments.linyi_warehouse.cap RUN_20261215_081620_relay
python -B -X utf8 -m experiments.linyi_warehouse.native --cap
python -B -X utf8 -m experiments.linyi_warehouse.native --cap --verify RUN_20261215_082156_audit
python -B -X utf8 -m experiments.linyi_warehouse.teaching RUN_20261215_082156_audit
python -B -X utf8 -m experiments.linyi_warehouse.dock
python -B -X utf8 -m experiments.linyi_warehouse.prepare
python -B -X utf8 -m experiments.linyi_warehouse.whole RUN_20261215_083752_prepare
python -B -X utf8 -m experiments.linyi_warehouse.audit RUN_20261215_083803_whole --first RUN_20261215_082632_whole
python -B -X utf8 -m experiments.linyi_warehouse.exposures
python -B -X utf8 -m experiments.linyi_warehouse.bounds RUN_20261215_092145_prepare
python -B -X utf8 -m experiments.linyi_warehouse.lineage
python -B -X utf8 -m experiments.linyi_warehouse.publish_local
python -B -X utf8 -m experiments.linyi_warehouse.browser_review RUN_20261215_095049_offline
python -B -X utf8 -m experiments.linyi_warehouse.plates
# 只读复查交付副本，依赖本机既有的验收包和受控明细
python -B -X utf8 -m experiments.linyi_warehouse.receipts RUN_20261215_095624_handover
```

这些是按父证据重做单个环节的命令。上游工况选择见 [parents.json](parents.json)，整仓与复核选择见 [selection.json](selection.json)。离线构造读取已核对的 exposure 批次。全链新版本须使用新引用、独立输入和输出目录，保留旧证据。先核对原生结果，再建立对应的回放，勿将新模型与旧时序混配。配套受控交付脚本不启动引擎、调度服务或求解器。

## 聚焦检查

本地复核采用 Git Bash、Python、Node 24、TypeScript 和原有的浏览器环境。把 pytest 临时目录设在新的验收目录内，不复用已有临时目录。

```bash
export PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1
export LY_TEACHING_AUDIT=RUN_20261215_082156_audit
export LY_GAUGE_TRACES=$(cygpath -w "$(realpath '../企业数据/LoadAgent_临沂整仓仿真_DEV/RUN_20261215_081620_relay/relay/native_traces.jsonl.gz')")
python -B -X utf8 -m pytest -p no:cacheprovider -q --basetemp="$(mktemp -d acceptance/临沂整仓仿真_20261215_080500/check/pytest-XXXXXXXX)" tests/test_linyi_warehouse*.py
node --test tests/test_linyi_warehouse*.mjs
node node_modules/typescript/bin/tsc --noEmit --project tsconfig.json --pretty false
```

生成只含汇总及合成图的证据表时，用 `python -B -X utf8 -m experiments.linyi_warehouse.records <新目录>`。目录须在本次独立验收根 `acceptance/临沂整仓仿真_20261215_080500` 下。报告由 Markdown 原稿和本版归档图表生成。进入完整图形界面时，整仓模型选择 Simulation 动态查看，Audit 为全速事件审计。运行生成的记录应留在可写受控路径下。

## 交付与回读

冻结的受控交付批次为 `RUN_20261215_095624_handover`。其 回执（本地 `artifacts/linyi_warehouse/RUN_20261215_095624_handover/receipt.json`） 固定了两个工程、两套仿真、报告、使用说明和 63 张表的校验关系。运行 `python -B -X utf8 -m experiments.linyi_warehouse.handover` 仅按既有冻结引用新建一份副本并检查离线入口。单独复核既有副本用上述 `receipts` 命令，程序从 CSV 重算各情景的时间、工序、资源、费用边界和货物量，不重跑调度。研究报告的原文及相应图表见上面的本地路径。验收包中的汇总与合成图没有逐票台账。

## 怎样解释结果

离场计数由固定规则触发，未执行利润放行。BASE 只是标准参数情景，尚无经营可行性。夹具动作验证不包含实物强度、轴荷、制动或通道安全认证。车等货与货等车按双方齐备和门检完成拆分。旧版失败及负例均保留，切勿将留置改成已交付或将缺失费用改成零。
