# UI06 导出架构 v1

统一只读档案投影供应页面、PDF、Excel、CSV及ZIP，保留同一Dataset/Run/车辆身份。

PDF：现有本地Chrome/Playwright打印独立报告HTML，中文系统字体随PDF嵌入；渲染时阻断网络。包含运行、统计、车辆明细、全部事件和质量，长表分页。

Excel复用现有openpyxl，导出8个业务Sheet；编号文本保留前导零，空值保留，表头写单位、北京时间及来源。CSV使用UTF-8 BOM，字段白名单并防止公式注入。

独立三维HTML：Vite本地构建IIFE，内嵌React、Three.js、OrbitControls、现有VehicleScene及样式和只读单车JSON。无CDN、import、fetch或本地服务依赖。导出只允许通过原坐标验证的车辆；缺坐标时说明能力缺项，不用截图替代。

每次导出创建唯一目录。ZIP内含综合PDF、XLSX、按车辆实际能力生成的PDF/HTML、五类CSV及manifest。manifest记录上下文、时间、范围、文件用途、SHA256与缺项；白名单投影排除密钥、私有路径、原工作簿和对话。

离线验收复制HTML到另一目录，以Chrome file://打开，断网且拦截HTTP/HTTPS；验证拾取/旋转/平移/缩放/播放/拖动，网络请求为0。
