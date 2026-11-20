"""动态车货匹配引擎（产品层，自 experiments/dynamic_dispatch_v1 晋升）。

模块：contracts（契约/fixture）、order_source（订单事件流端口）、cargo_pool（待配池
时效状态机）、dispatch_engine（事件驱动决策 + B 规则 + 可选 3D 深检）、interactive
（交互式会话）、cp_sat_allocator / cp_sat_multiday（可选精确求解，需 ortools——仅被
引擎在 allocator="cp_sat" 时惰性导入，缺失自动回退贪心）。

治理：experiments/dynamic_dispatch_v1 与 experiments/ortools_benchmark_v1 的对应模块
已改为本包的兼容 re-export（旧实验/测试入口不变）。
"""
