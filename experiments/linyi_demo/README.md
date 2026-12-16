# 临沂仓配设备交接三维教学仿真

本例用一个固定班次演示 40 票、369 件、46 托货物和 8 辆车的交接。可以切换正常班次、码托检修、整票隔离、车辆未到、晚到车辆、固定复核未通过、途中延误、期初积压和结算练习。车单固定，数据为教学构造，结果仅供仿真学习，不用于实车放行、运价核算或优化收益评估。

## 离线构建和使用

在仓库根目录运行以下命令。已验证环境为 Node.js 24.18.0 和 Vite 8.2.0。首次准备依赖可在有 npm 缓存或联网的环境按根目录锁文件执行 `npm ci`。依赖齐备后，构建和使用均不需要联网、Python、AnyLogic、历史实验目录或业务数据库。

```sh
node experiments/linyi_demo/build.mjs
```

命令会打印新建的 `exports/linyi_demo/build-*/设备交接三维联调.html` 路径。每次构建独立存放，旁边的 `checks.json` 记录本次场景、历史对照、九份计算结果和 HTML 的 SHA-256 摘要。

1. 用支持 WebGL 2 的桌面浏览器打开 HTML。可单独复制该文件到其他电脑。
2. 选择情景并播放，拖动时间轴查看交接。在“作业台账”中核对票货与设备记录。
3. 进入“模型核验”，点击“重算并核对 9 个情景”。浏览器使用本地 Web Crypto 计算摘要。若浏览器限制本地文件的摘要功能，可用下方 Node.js 测试核验。

```sh
node --test tests/test_linyi_demo.mjs
```

测试会核对随附 AnyLogic 工程内嵌的构造场景、离线页面和九份台账摘要，并从 Three.js 的 CPU 实例矩阵回读 71 次半毫米标高的贴标签接触点，容差为 0.02 毫米。测试不启动浏览器或 AnyLogic。

## 输入与核验范围

- [本版教学场景](../linyi_automation/scene.json) 将未启用的候选站点 `L06-P02` 更名为“东胜二站”。八辆车均不使用该站。场景中的 `provenance.base_synthetic_input` 标识最初的基础教学输入。
- [几何夹具](geometry.json) 来自历史教学模型 `clearance.assets(scene, True)` 的紧凑 JSON，包含 8,236 个固定构件、输送布局和设备模板。机构版本为 `RECESSED_PRINT_CAP_V1`。构建使用原有教学模块的半毫米坐标修正。
- [历史审计摘要](audit.json) 摘自 `RUN_20261215_082716_teaching/app/teaching-checks.json`，原报告 SHA-256 为 `8111b2c0b676d3357346aa882b7671fef5278808d55459712e3f140c5aea644b`。对照来自 AnyLogic 个人学习版 8.9.10 的 `RUN_20261215_082156_audit`。其中 11,045 个承托样本仅覆盖历史正常班次。
- 本版构建用 TypeScript 对九个情景各重算一次，对完整台账做 SHA-256 比对。九份台账与历史原生输出均一致，共 93,564 段运动。新工程本身的原生运行结果需另行验证。新旧场景和工程的字节指纹不同。

| 文件 | SHA-256 |
| --- | --- |
| 本版教学场景 | `a4fe67ee77e5a1f2842a07c3ae72099ec4eb9dc1cda55b3b39563b0509593f49` |
| [本版 AnyLogic 工程](anylogic/LinyiAutomatedHub.alp) | `40a340ddf85e27d7a4826be8465eda2921173f4d78357fd48dabdeefa00b67f2` |
| 本版 HTML（上述环境） | `e8c6f2f4c0ff252a325449111c248f8c630eb9eec1eea6480ba00a2a9a11c4fc` |
| 历史教学场景 | `d1e0ed9c0ac97f913b73453c177e6328a71eca8946452dfea90d38429e37e22f` |
| 历史 AnyLogic 工程 | `a60c7faa415f90397af9e59b6270edf55b3008535b98c91b98ec4152ab56732f` |
