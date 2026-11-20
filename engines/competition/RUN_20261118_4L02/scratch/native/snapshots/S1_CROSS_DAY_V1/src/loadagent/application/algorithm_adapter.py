"""
LoadAgent 算法适配器
====================
定义统一求解接口，支持本地 Python 和远程 HTTP 两种实现。
planner.py 只依赖此接口，不感知算法来源。

**外部算法接入方式：**
1. 实现一个 HTTP 服务，端点 POST /solve_loading_plan
   请求 JSON: {cargo, vehicle, rules, objective, scenario_id}
   响应 JSON: {status, result, unplaced, risks, metrics, message}
   详见 docs/notes/HTTP_API_接口文档.md

2. 修改 config.json: {"algorithm": {"mode": "remote", "remote": {"url": "http://..."}}}

**切换方式：**
  config.json → mode: "local"  → 使用本地 packing.py（默认）
  config.json → mode: "remote" → 调用外部 HTTP 服务，失败时自动回退本地
"""

import json
import logging
import math
import time
import warnings
import urllib.request
import urllib.error
from pathlib import Path
from typing import Optional

import pandas as pd

from src.loadagent.domain.packing.ports import AlgorithmSolver


_LOG = logging.getLogger("loadagent.application.algorithm_adapter")


# ═══════════════════════════════════════════════════════════
# 1. 抽象接口
# ═══════════════════════════════════════════════════════════
# AlgorithmSolver 端口已下沉至 domain/packing/ports.py（工程审查 A-1 修复），
# 此处仅 re-export 以保持既有 import 兼容（含根 shim 与 experiments 引用）。
# 本地实现见下方 LocalSolver / HttpSolver。


# ═══════════════════════════════════════════════════════════
# 2. 本地 Python 实现
# ═══════════════════════════════════════════════════════════
class LocalSolver(AlgorithmSolver):
    """V1 贪心+分层启发式装箱算法（纯 Python）。"""

    def solve(self, cargo_df, vehicle_row, config=None):
        t0 = time.time()

        from src.loadagent.domain.packing.packing import pack_cargo

        strategy = (config or {}).get("sorting_strategy", "default")
        # 如果 cargo_df 已有 sort_order 列（planner 已排过序），跳过重复排序
        if "sort_order" not in cargo_df.columns:
            from src.loadagent.domain.packing.sorting import sort_cargo

            sorted_df = sort_cargo(cargo_df, strategy=strategy, vehicle_row=vehicle_row)
        else:
            sorted_df = cargo_df

        result_df, unplaced_df = pack_cargo(sorted_df, vehicle_row)

        elapsed_ms = round((time.time() - t0) * 1000)

        result_records = result_df.to_dict("records") if len(result_df) > 0 else []
        unplaced_records = unplaced_df.to_dict("records") if len(unplaced_df) > 0 else []

        # 计算体积利用率（近似）
        Lv = vehicle_row.get("inner_length_cm", 1)
        Wv = vehicle_row.get("inner_width_cm", 1)
        Hv = vehicle_row.get("inner_height_cm", 1)
        vol_total = Lv * Wv * Hv
        vol_used = sum(
            r.get("dim_x", 0) * r.get("dim_y", 0) * r.get("dim_z", 0) for r in result_records
        )
        vol_util = round(vol_used / vol_total, 4) if vol_total > 0 else 0.0

        return {
            "status": "partial" if unplaced_records else "ok",
            "result": result_records,
            "unplaced": unplaced_records,
            "metrics": {
                "volume_utilization": vol_util,
                "item_count_placed": len(result_records),
                "item_count_total": len(result_records) + len(unplaced_records),
                "elapsed_ms": elapsed_ms,
                "solver": "local_python",
            },
            "message": "",
        }


# ═══════════════════════════════════════════════════════════
# 3. 远程 HTTP 实现
# ═══════════════════════════════════════════════════════════
class HttpSolver(AlgorithmSolver):
    """
    通过 HTTP POST 调用外部算法服务。

    协议：POST {url}/solve_loading_plan
    请求体 JSON：{cargo, vehicle, rules, objective, scenario_id}
    响应体 JSON：{status, result, unplaced, risks, metrics, message}
    """

    def __init__(self, base_url: str, timeout: int = 30):
        self.base_url = base_url.rstrip("/")
        # 自动识别 URL 是否已包含 endpoint，避免双重拼接
        if self.base_url.endswith("/solve_loading_plan"):
            self.endpoint = self.base_url
        else:
            self.endpoint = f"{self.base_url}/solve_loading_plan"
        self.timeout = timeout

    def solve(self, cargo_df, vehicle_row, config=None):
        # 构建请求 JSON
        payload = self._build_request(cargo_df, vehicle_row, config)

        try:
            data = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
            req = urllib.request.Request(
                self.endpoint,
                data=data,
                headers={"Content-Type": "application/json; charset=utf-8"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                response = json.loads(resp.read().decode("utf-8"))

            # 标准化响应为统一格式
            normalized = self._normalize_response(response)
            error = self._validate_response(
                normalized,
                set(cargo_df["cargo_id"].astype(str)),
                cargo_dimensions={
                    str(row["cargo_id"]): (
                        float(row["length_cm"]),
                        float(row["width_cm"]),
                        float(row["height_cm"]),
                    )
                    for _, row in cargo_df.iterrows()
                },
                vehicle_dimensions=(
                    float(vehicle_row["inner_length_cm"]),
                    float(vehicle_row["inner_width_cm"]),
                    float(vehicle_row["inner_height_cm"]),
                ),
            )
            if error:
                return {
                    "status": "failed",
                    "result": [],
                    "unplaced": [],
                    "metrics": {},
                    "message": f"远程算法响应无效：{error}",
                }
            return normalized

        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")
            return {
                "status": "failed",
                "result": [],
                "unplaced": [],
                "metrics": {},
                "message": f"HTTP {e.code}: {body[:200]}",
            }
        except urllib.error.URLError as e:
            return {
                "status": "failed",
                "result": [],
                "unplaced": [],
                "metrics": {},
                "message": f"网络错误: {e.reason}",
            }
        except json.JSONDecodeError as e:
            return {
                "status": "failed",
                "result": [],
                "unplaced": [],
                "metrics": {},
                "message": f"响应 JSON 解析失败: {e}",
            }
        except Exception as e:
            return {
                "status": "failed",
                "result": [],
                "unplaced": [],
                "metrics": {},
                "message": f"未知错误: {e}",
            }

    def _build_request(self, cargo_df, vehicle_row, config) -> dict:
        """将 DataFrame 转为 API 所需的 JSON 格式。"""
        cargo_list = cargo_df.to_dict("records")

        # 转换 numpy 类型为 Python 原生类型
        for item in cargo_list:
            for k, v in item.items():
                if hasattr(v, "item"):  # numpy scalar
                    item[k] = v.item()

        vehicle_info = {}
        for k, v in vehicle_row.items():
            vehicle_info[k] = v.item() if hasattr(v, "item") else v

        rules = (config or {}).get(
            "rules_enabled",
            [
                "R001",
                "R002",
                "R003",
                "R004",
                "R005",
                "R006",
                "R007",
                "R008",
                "R009",
                "R010",
                "R011",
            ],
        )

        return {
            "api_version": "1.0",
            "cargo": cargo_list,
            "vehicle": vehicle_info,
            "rules": rules,
            "sorting_strategy": (config or {}).get("sorting_strategy", "default"),
            "objective": (config or {}).get("objective", "max_utilization"),
            "scenario_id": (config or {}).get("scenario_id", "v1_default"),
        }

    @staticmethod
    def _normalize_response(raw: dict) -> dict:
        """将外部 API 响应标准化为统一格式。支持版本协商。"""
        resp_version = raw.get("api_version", "1.0")
        if resp_version != "1.0":
            # 未知版本：标记警告但尝试兼容解析
            msg = raw.get("message", "")
            raw["message"] = f"[版本警告: 外部服务返回api_version={resp_version}，期望1.0] {msg}"
        result = raw.get("result", raw.get("placed", []))
        unplaced = raw.get("unplaced", [])
        metrics = raw.get("metrics", {})
        return {
            "status": raw.get("status", "ok"),
            "result": result if result is not None else [],
            "unplaced": unplaced if unplaced is not None else [],
            "metrics": metrics if metrics is not None else {},
            "message": raw.get("message", ""),
        }

    @staticmethod
    def _validate_response(
        response: dict,
        cargo_ids: set,
        *,
        cargo_dimensions: Optional[dict] = None,
        vehicle_dimensions: Optional[tuple] = None,
    ) -> Optional[str]:
        """校验远程求解器响应，避免不可信坐标进入后续规则与报告。"""
        if response.get("status") != "ok":
            return None

        result = response.get("result")
        unplaced = response.get("unplaced")
        if not isinstance(result, list) or not isinstance(unplaced, list):
            return "result 和 unplaced 必须为列表"

        placed_ids = set()
        for index, item in enumerate(result):
            if not isinstance(item, dict):
                return f"result[{index}] 必须为对象"
            cargo_id = str(item.get("cargo_id", ""))
            if cargo_id not in cargo_ids:
                return f"未知货物 {cargo_id}"
            if cargo_id in placed_ids:
                return f"货物 {cargo_id} 重复出现"
            placed_ids.add(cargo_id)

            required = ("x", "y", "z", "orientation", "dim_x", "dim_y", "dim_z")
            if any(field not in item for field in required):
                return f"货物 {cargo_id} 缺少放置几何字段"
            coordinates = (item["x"], item["y"], item["z"])
            dimensions = (item["dim_x"], item["dim_y"], item["dim_z"])
            if any(
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(float(value))
                for value in coordinates + dimensions
            ):
                return f"货物 {cargo_id} 的坐标和尺寸必须为有限数值"
            if any(value < 0 for value in coordinates):
                return f"货物 {cargo_id} 坐标必须为非负数"
            if any(value <= 0 for value in dimensions):
                return f"货物 {cargo_id} 尺寸必须为正数"
            if (
                isinstance(item["orientation"], bool)
                or not isinstance(item["orientation"], int)
                or item["orientation"] not in range(6)
            ):
                return f"货物 {cargo_id} orientation 必须为 0 到 5 的整数"

            if vehicle_dimensions is not None:
                for coordinate, dimension, limit, axis in zip(
                    coordinates, dimensions, vehicle_dimensions, ("X", "Y", "Z")
                ):
                    if coordinate + dimension > float(limit) + 1e-9:
                        return f"货物 {cargo_id} 的 {axis} 方向放置超过车辆边界"

            if cargo_dimensions is not None and cargo_id in cargo_dimensions:
                length, width, height = map(float, cargo_dimensions[cargo_id])
                expected_by_orientation = {
                    0: (length, width, height),
                    1: (width, length, height),
                    2: (length, height, width),
                    3: (height, length, width),
                    4: (width, height, length),
                    5: (height, width, length),
                }
                expected = expected_by_orientation[item["orientation"]]
                if any(
                    abs(float(actual) - wanted) > 1e-6
                    for actual, wanted in zip(dimensions, expected)
                ):
                    return f"货物 {cargo_id} 的 orientation 与放置尺寸不一致"

        unplaced_ids = set()
        for index, item in enumerate(unplaced):
            if not isinstance(item, dict):
                return f"unplaced[{index}] 必须为对象"
            cargo_id = str(item.get("cargo_id", ""))
            if cargo_id not in cargo_ids:
                return f"未知货物 {cargo_id}"
            if cargo_id in placed_ids or cargo_id in unplaced_ids:
                return f"货物 {cargo_id} 重复出现"
            unplaced_ids.add(cargo_id)
        if placed_ids | unplaced_ids != cargo_ids:
            missing = sorted(cargo_ids - placed_ids - unplaced_ids)
            return f"响应遗漏货物：{', '.join(missing)}"
        return None


def _get_bldf_solver():
    """延迟导入 BLDFSolver，避免循环依赖。"""
    from src.loadagent.domain.packing.bldf_packing import BLDFSolver

    return BLDFSolver()


# ═══════════════════════════════════════════════════════════
# 4. 适配器（统一入口）
# ═══════════════════════════════════════════════════════════
class AlgorithmAdapter:
    """
    算法适配器：根据配置文件选择本地或远程求解器。
    远程不可用时自动切换为本地保底。
    """

    def __init__(self, config_path: str = "config.json", force_mode: str = ""):
        """
        参数
        ----
        config_path : str
            配置文件路径（JSON 格式）。
        force_mode : str
            运行时强制指定算法模式（"local"/"bldf"/"remote"），覆盖 config.json。
            为空字符串时不覆盖。
        """
        self.config = self._load_config(config_path)
        if force_mode and force_mode in (
            "local",
            "bldf",
            "block_space",
            "agent_system",
            "multi_start",
            "remote",
        ):
            self.config.setdefault("algorithm", {})["mode"] = force_mode
        elif force_mode:
            # 未识别的 mode，打印警告并回退为 local
            warnings.warn(
                f"未识别的 algo_mode '{force_mode}'，已回退为 'local'。有效值：local, bldf, remote"
            )
            self.config.setdefault("algorithm", {})["mode"] = "local"
        self._solver_cache = None

    @staticmethod
    def _load_config(path: str) -> dict:
        """加载配置文件，文件不存在时使用默认配置。"""
        cfg_path = Path(path)
        if cfg_path.exists():
            try:
                with open(cfg_path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except (OSError, ValueError) as exc:
                _LOG.warning("config load failed at %s; using defaults: %r", cfg_path, exc)
                return {}

        # 默认配置：纯本地
        return {
            "algorithm": {
                "mode": "local",
                "local": {"strategy": "shelf", "sorting": "default"},
                "remote": {
                    "url": "http://localhost:8080/solve_loading_plan",
                    "timeout_seconds": 30,
                    "retry_count": 2,
                    "fallback_to_local": True,
                },
            },
        }

    def get_solver(self) -> AlgorithmSolver:
        """
        获取当前配置对应的求解器实例。
        结果会被缓存，配置变更需重建适配器实例。
        """
        if self._solver_cache is not None:
            return self._solver_cache

        algo_cfg = self.config.get("algorithm", {})
        mode = algo_cfg.get("mode", "local")

        if mode == "remote":
            remote_cfg = algo_cfg.get("remote", {})
            self._solver_cache = HttpSolver(
                base_url=remote_cfg.get("url", "http://localhost:8080/solve_loading_plan"),
                timeout=remote_cfg.get("timeout_seconds", 30),
            )
        elif mode == "bldf":
            self._solver_cache = _get_bldf_solver()
        elif mode in ("block_space", "agent_system"):
            from src.loadagent.domain.packing.block_space_packing import BlockSpaceSolver

            self._solver_cache = BlockSpaceSolver()
        elif mode == "multi_start":
            from src.loadagent.domain.packing.multistart_solver import MultiStartSolver

            self._solver_cache = MultiStartSolver()
        else:
            self._solver_cache = LocalSolver()

        return self._solver_cache

    def solve_with_fallback(
        self,
        cargo_df: pd.DataFrame,
        vehicle_row: dict,
        config: dict = None,
    ) -> dict:
        """
        调用求解器，远程失败时自动回退到本地。

        返回格式与 AlgorithmSolver.solve() 一致。
        """
        algo_cfg = self.config.get("algorithm", {})
        mode = algo_cfg.get("mode", "local")
        fallback_enabled = algo_cfg.get("remote", {}).get("fallback_to_local", True)
        retry_count = algo_cfg.get("remote", {}).get("retry_count", 1)

        # ── 本地模式：直接调用 ──
        if mode in ("local", "bldf", "block_space", "agent_system", "multi_start"):
            result = self.get_solver().solve(cargo_df, vehicle_row, config)
            result.setdefault("fallback_applied", False)
            return result

        # ── 远程模式：尝试远程，失败回退本地 ──
        remote_solver = self.get_solver()
        for attempt in range(retry_count + 1):
            result = remote_solver.solve(cargo_df, vehicle_row, config)
            if result["status"] == "ok":
                result.setdefault("fallback_applied", False)
                return result
            if attempt < retry_count:
                time.sleep(0.5 * (2**attempt))  # 指数退避: 0.5s, 1s, 2s

        # 远程彻底失败
        if fallback_enabled:
            local_result = LocalSolver().solve(cargo_df, vehicle_row, config)
            local_result["message"] = (
                f"[FALLBACK] 远程算法不可用({remote_solver.base_url})，"
                f"已切换本地算法。原因: {result.get('message', '未知')}"
            )
            local_result["fallback_applied"] = True
            return local_result

        result.setdefault("fallback_applied", False)
        return result  # 不回退，返回失败结果

    @property
    def mode(self) -> str:
        """当前模式：local 或 remote。"""
        return self.config.get("algorithm", {}).get("mode", "local")


# ═══════════════════════════════════════════════════════════
# 测试
# ═══════════════════════════════════════════════════════════
if __name__ == "__main__":
    import sys, os

    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

    print("=" * 60)
    print("  LoadAgent 算法适配器 — 测试")
    print("=" * 60)

    # 测试数据
    cargo = pd.DataFrame(
        {
            "cargo_id": ["T01", "T02", "T03"],
            "length_cm": [80, 70, 60],
            "width_cm": [50, 45, 40],
            "height_cm": [40, 35, 30],
            "weight_kg": [300, 200, 150],
            "fragile": ["no", "yes", "no"],
            "can_rotate": ["yes", "yes", "yes"],
            "can_stack": ["yes", "no", "yes"],
            "unload_seq": [1, 1, 1],
        }
    )
    vehicle = {
        "vehicle_id": "V960",
        "inner_length_cm": 960,
        "inner_width_cm": 240,
        "inner_height_cm": 250,
        "max_weight_kg": 14000,
    }

    # ── 测试 1：本地求解器 ──
    print("\n[测试 1] 本地求解器")
    local = LocalSolver()
    r1 = local.solve(cargo, vehicle)
    print(f"  status={r1['status']} | placed={r1['metrics']['item_count_placed']}")
    print(
        f"  volume_util={r1['metrics']['volume_utilization']:.4f} elapsed={r1['metrics']['elapsed_ms']}ms"
    )

    # ── 测试 2：适配器（本地模式） ──
    print("\n[测试 2] 适配器 (config 指定 local)")
    adapter = AlgorithmAdapter()
    print(f"  mode={adapter.mode}")
    r2 = adapter.solve_with_fallback(cargo, vehicle)
    print(f"  status={r2['status']} | placed={r2['metrics']['item_count_placed']}")
    assert r2["status"] == "ok", "本地模式应成功"

    # ── 测试 3：HTTP 求解器对不存在的服务自动回退 ──
    print("\n[测试 3] HTTP 求解器 → 服务不存在 → 预期回退本地")
    http_solver = HttpSolver("http://127.0.0.1:19999")
    r3 = http_solver.solve(cargo, vehicle)
    if r3["status"] == "failed":
        print(f"  远程失败（预期）: {r3['message'][:60]}")
        # 模拟 fallback
        fallback = LocalSolver().solve(cargo, vehicle)
        print(
            f"  回退本地: status={fallback['status']} placed={fallback['metrics']['item_count_placed']}"
        )
    else:
        print(f"  意外成功: {r3['status']}")

    # ── 测试 4：接口兼容性（HTTP 响应的字段标准化） ──
    print("\n[测试 4] 外部 API 响应格式兼容")
    raw_response = {
        "status": "ok",
        "placed": [{"cargo_id": "X01", "x": 0, "y": 0, "z": 0}],
        "unplaced": [],
        "metrics": {"utilization": 0.42},
    }
    normalized = HttpSolver._normalize_response(raw_response)
    print(f"  result字段(来自placed): {len(normalized['result'])} 件")
    print(f"  metrics保留: {normalized['metrics']}")

    print(f"\n{'=' * 60}")
    print("  全部测试完成")
    print(f"{'=' * 60}")
