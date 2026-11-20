"""Packing-solver port types owned by the domain layer.

The domain must not import ``application``.  ``AlgorithmSolver`` is the
port every concrete solver (local Python, remote HTTP, multi-start, shelf)
implements; adapters in ``application.algorithm_adapter`` provide the actual
implementations and are injected at composition time.

Move: 2026-08-11 (engineering audit A-1) — the ABC previously lived in
``application/algorithm_adapter.py`` and ``domain/packing/multistart_solver.py``
imported it, creating a domain -> application reverse dependency that was only
kept acyclic by lazy imports.  ``application.algorithm_adapter`` now re-exports
this class for backward compatibility.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

import pandas as pd


class AlgorithmSolver(ABC):
    """装箱算法求解器的抽象基类。所有实现（本地/远程）必须实现 solve()。"""

    @abstractmethod
    def solve(
        self,
        cargo_df: pd.DataFrame,
        vehicle_row: dict,
        config: dict = None,
    ) -> dict:
        """
        求解单辆车的装箱问题。

        参数
        ----
        cargo_df : pd.DataFrame
            已排序的货物表。
        vehicle_row : dict
            单辆车的参数。需含 vehicle_id, inner_length_cm, inner_width_cm,
            inner_height_cm, max_weight_kg。
        config : dict or None
            额外配置（策略名、排序方式等）。

        返回
        ----
        dict {
            "status": "ok" | "partial" | "failed",
            "result": [ 装车结果列表 ],
            "unplaced": [ 未装货物列表 ],
            "metrics": {
                "volume_utilization": 0.35,   # 体积利用率
                "item_count_placed": 10,
                "item_count_total": 12,
                "elapsed_ms": 42,
            },
            "message": ""   # 失败时填写原因
        }
        """
        ...
