# UI06 变更记录

2026-11-05 · SHOWCASE-UI06-FINAL。

1. P0只读检查真实模型、SQLite、状态来源、原Placement和事件关系，建立保护哈希与导出方案。
2. P1全量运行目录、业务搜索、日期/数据集/来源/策略/状态筛选与上下文选择。
3. P2概览、车辆、事件和数据质量；复用UI03/04/05的事实与导航接口。
4. P3本地Chrome PDF、openpyxl八表报告、UTF-8 CSV；编号文本和空值保留，导出内容白名单。
5. P4内嵌React/Three.js/OrbitControls/VehicleScene的单文件HTML；消除Node环境引用，断网回放通过。
6. P5ZIP、manifest、校验与导出目录清单；下载失败提示、文件名身份后缀、完整性复核。
7. P6业务分类浏览、字段查询、分页、排序、详情和关联追溯；所有SQLite连接ro/query_only。
8. P7真实Chrome双分辨率、原生PDF、工作簿读回、离线文件、数据隔离与哈希验收。
9. P8六页导航与前五页聚焦回归，停止新增页面。

UI05只接收新增的可选车辆导航参数，三维组件保持。UI01解析、UI02场景、UI03事件体系、UI04模型和原算法保持。数据只读，导出写入独立exports/ui06目录，已加入忽略与静态访问隔离规则。

复建：`npm ci`、`python -m pip install -r requirements.txt`、`npm run build`；运行需本地Chrome。沿用原启动脚本，不新增一级页面或日常入口。
