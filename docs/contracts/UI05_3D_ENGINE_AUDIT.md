# UI05 三维引擎审计

现有React19/TypeScript/Vite、Three.js0.185.1，UI02使用Three.WebGLRenderer和OrbitControls，无R3F。现有箱体、材质、canvas标签、射线拾取及ResizeObserver模式可复用。仓库货车模型为整体作业概览比例，不具有真实车内尺寸，故UI05用同一引擎按已核验内部尺寸建立轻量车厢组件。

无新增依赖、远程资产或字体。单车只创建一个WebGLRenderer，货物共享箱体几何；逐步变化仅更新实例矩阵/颜色，不重建场景。离页释放材质、纹理、几何、事件、observer、动画帧和renderer。

视角、旋转/缩放/平移、射线悬停/选中使用现有同款OrbitControls。货架和warehouseState.cargoPosition不进入车厢坐标链。
