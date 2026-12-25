"""Bounded, deterministic corner search for integer floor plans. Requires JDK 17."""
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory


VERSION = "CORNER_V1"


class Runner:
    """Compile once in isolation and reuse a single search worker on serial calls."""

    _worker = None

    def __enter__(self):
        if self._worker is not None:
            raise RuntimeError("Runner 已启动")
        self._tmp = TemporaryDirectory(prefix="linyi-corner-")
        directory = self._tmp.name
        try:
            source = Path(__file__).resolve().with_name("Corner.java")
            subprocess.run(
                ["javac", "-encoding", "UTF-8", "--release", "17", "-proc:none",
                 "-d", directory, str(source)], cwd=directory, check=True,
            )
            self._worker = subprocess.Popen(
                ["java", "-Xmx128m", "-XX:ActiveProcessorCount=1", "-cp", directory, "Corner"],
                cwd=directory, stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8",
            )
        except BaseException:
            self._tmp.cleanup()
            raise
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            with self._worker as worker:
                worker.stdin.close()
                code = worker.wait()
                if code and exc_type is None:
                    raise RuntimeError(f"Corner 进程异常退出，退出码 {code}")
        finally:
            self._worker = None
            self._tmp.cleanup()

    def solve(self, shapes, length=60, width=25, limit=2097152, seed=0):
        """Return placements in input order. UNKNOWN is never an infeasibility proof."""
        if self._worker is None:
            raise RuntimeError("请在 with Runner() 上下文中调用 solve")
        if not all(type(v) is int for v in (length, width, limit, seed)):
            raise TypeError("length、width、limit 和 seed 必须是整数")
        if min(length, width) <= 0 or not 0 <= limit < 2**31:
            raise ValueError("场地边长必须为正，limit 取值范围为 [0, 2^31)")
        pieces = []
        for a, b in shapes:
            if type(a) is not int or type(b) is not int or min(a, b) <= 0:
                raise ValueError("矩形的两边必须是正整数")
            pieces.append(tuple(sorted((a, b))))
        stats = dict(version=VERSION, limit=limit, seed=seed, status="UNKNOWN",
                     nodes=0, starts=0, depth=0)

        def finish(reason, answer=None):
            stats["stop_reason"] = reason
            if answer is not None:
                stats["status"] = "FEASIBLE"
            return answer, stats

        if not pieces:
            return finish("empty", [])
        if not limit:
            return finish("node_limit")
        short, long = sorted((length, width))
        if sum(a*b for a, b in pieces) > length * width or any(
                a > short or b > long for a, b in pieces):
            return finish("area_or_side")
        # A board row and the oriented type set each fit in one Java long.
        if long > 63 or len(pieces) > 96 or len(set(pieces)) > 31:
            return finish("representation_limit")
        params = [length, width, limit, seed % (1 << 64)]
        params.extend(v for p in pieces for v in p)
        self._worker.stdin.write(" ".join(map(str, params)) + "\n")
        self._worker.stdin.flush()
        line = self._worker.stdout.readline()
        if not line:
            raise RuntimeError("Corner 进程未返回结果")
        reason, nodes, starts, depth, *coords = line.split()
        stats.update(nodes=int(nodes), starts=int(starts), depth=int(depth))
        if not 0 <= stats["nodes"] <= limit:
            raise RuntimeError("Corner 节点计数超出预算")
        if reason != "witness":
            if reason not in ("node_limit", "search_stopped") or coords:
                raise RuntimeError("Corner 返回未知状态")
            return finish(reason)
        if len(coords) != 4 * len(pieces):
            raise RuntimeError("Corner 返回的矩形数量错误")
        answer = [tuple(map(int, coords[i:i+4])) for i in range(0, len(coords), 4)]
        _verify(pieces, length, width, answer)
        return finish(reason, answer)


def _verify(pieces, length, width, answer):
    occupied = set()
    for (a, b), (x, y, dx, dy) in zip(pieces, answer, strict=True):
        if not (0 <= x <= length - dx and 0 <= y <= width - dy
                and (dx, dy) in ((a, b), (b, a))):
            raise RuntimeError("Corner 结果尺寸、顺序或边界错误")
        for i in range(x, x+dx):
            for j in range(y, y+dy):
                if (i, j) in occupied:
                    raise RuntimeError("Corner 结果存在重叠")
                occupied.add((i, j))
