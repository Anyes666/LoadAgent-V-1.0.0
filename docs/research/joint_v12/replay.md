# 在工作台后端回放联合优化轨迹

在隔离研究检出的根目录运行本页命令。先按[最小算例](RUNBOOK.md#最小算例)生成合成批次，并沿用其中的 `$batch`。后端从 `LOADAGENT_JOINT_REPLAY` 指定的一个实验批次读取成功的仿真轨迹，未设置时显示关闭状态。研究回放使用 GET。实验分区、种子和完整方法标识可在轨迹目录接口核对。

## 启动和退出

以下 PowerShell 为这次查看分配临时端口，在新的临时目录创建输入、仓储及后端配套索引库。先复制输出的页面地址，再打开浏览器。输入仿真分钟后点击“查看该时点”，清空分钟后可查看完整轨迹。按 Ctrl+C 关闭这个临时服务。

```powershell
$batchPath = (Resolve-Path -LiteralPath $batch).Path
$localDb = Join-Path ([System.IO.Path]::GetTempPath()) ('loadagent-replay-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $localDb | Out-Null
$listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, 0)
$listener.Start()
$replayPort = $listener.LocalEndpoint.Port
$listener.Stop()
$oldReplayRoot = $env:LOADAGENT_JOINT_REPLAY
try {
    $env:LOADAGENT_JOINT_REPLAY = $batchPath
    Write-Output "http://127.0.0.1:$replayPort/api/research/joint-replay/view"
    python -B -X utf8 backend.py --port $replayPort --db (Join-Path $localDb 'showcase.sqlite3') --competition-only
} finally {
    if ($null -eq $oldReplayRoot) {
        Remove-Item Env:LOADAGENT_JOINT_REPLAY -ErrorAction SilentlyContinue
    } else {
        $env:LOADAGENT_JOINT_REPLAY = $oldReplayRoot
    }
}
```

接口根为 `/api/research/joint-replay`。追加 `/catalog` 返回轨迹清单，追加 `/view` 打开中文页面。根路径传 `case` 返回一条轨迹的 JSON，另支持 `line` 和非负整数 `at`。例如 `?case=synthetic-example&line=兰州&at=148`。程序化访问时使用 URL 编码。目录只列出本批次具有成功清单的仿真，输入文件按内容 SHA-256 验证，用户参数不能指定文件路径。单独隔离开发轨迹时，可在新目录仅复制要查验的 `raw/<case>/` 及其清单引用的 `inputs/<data_hash>.json`；验收测试使用这种方式。

## 时点、余货与费用

- 截至第 t 分钟的状态包含该分钟已记录的所有事件，保留源文件相同时刻的先后顺序。页面只列此时已出现的 HU。订单有货物信息送达后才显示申报总数、时限及拆批政策。申报尚未到场的 HU 只计数量。
- 每条线显示月台、许可站序、当前可选 HU 和各状态数量。每票的“尚欠 HU”取申报量减已交接量。取消的预约释放货物，重新可选；撤销的那次分配仍保留在该票的车次明细。
- 车次详情含预约时的布局、合法装车及分站卸货顺序。实际到场、离场和交接随事件出现。已知资源预约可能起止于未来，页面单列“登记分钟”。车辆实际释放采购名额后才出现该名额的终止时间。
- 网点卸货结束后才展示该站的实际余货与余载，未执行的未来停靠只有原预约方案。模型记录同站成组作业的开始与结束，页面的规划卸序用于几何可行性核对。
- 金额单位在机器账本中为人民币分，页面显示元。关账应付行在 `ORDER_CLOSE` 发生时入账，计费区间可以早于入账时刻。每行保留数量、单价、对象、计费起止、入账分钟和金额。
- 未填分钟时可在完整 JSON 检查原始车次记录及执行校验。页面筛选和回放查询按冻结记录重建视图，数据存取为只读。

## 回归测试与原研究验收

默认测试使用程序生成的合成轨迹。下列命令会启用临时回环端口和独立数据库，并在测试退出时结束该进程。可在获准读取原开发轨迹后设置 `JOINT_REPLAY_DEV_CASE`，额外检查原兰州车次。该环境变量应指向原联合批次中的 `raw/r4-normal-301-j`。

```powershell
python -B -X utf8 -m pytest -p no:cacheprovider -q tests/test_joint_replay.py
```

原研究验收命令如下。

```powershell
$env:JOINT_REPLAY_DEV_CASE = (Resolve-Path -LiteralPath 'artifacts/joint-research/RUN_20261125_222234_joint/raw/r4-normal-301-j').Path
python -B -X utf8 -m pytest -p no:cacheprovider -q -s tests/test_joint_replay.py
```

原研究档案记载四项测试通过，使用真实 `backend.serve`、动态回环端口和临时数据库。测试分别验证启用/关闭时的 JSON 与页面、中文标签与筛选字段、默认策略 `S1_BATCH_V2` 和经营规则 `ECONOMIC_20H_V1`、回放 POST 无写入入口、非法选择器、冻结输入哈希、取消后的待运状态、预约区间与事后关账时点。试验进程只终止自己启动的后端。

原研究的合成 R4 开发轨迹 `r4-normal-301-j` 的兰州车次 `TR000001` 第 148 分钟预约，已入账 12.00 元，第 206 分钟离场。第一站第 1532 分钟卸货结束，剩余 5 个 HU、2,787 kg。前一分钟的时点查询不显示这次卸后结果。第二站第 1596 分钟卸后余货为零。兰州整线完整应付 40,380.00 元，与原始费用 CSV 按线路重算一致。中文页面另经 1280 × 960 桌面静态渲染查看了标题、筛选、首屏状态合计与订单表。最终留出没有参与这些产品检查。
