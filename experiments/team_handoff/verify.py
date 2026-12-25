"""Verify the portable checkout without opening daily services or using a cloud account."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]


def check_synthetic():
    folder = ROOT / "datasets/synthetic"
    entries = (folder / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    if not entries:
        raise ValueError("没有合成样例清单")
    for entry in entries:
        expected, filename = entry.split("  ", 1)
        if hashlib.sha256((folder / filename).read_bytes()).hexdigest() != expected:
            raise ValueError(f"合成样例与清单不符 {filename}")
    print(f"合成样例及索引校验通过 {len(entries)}", flush=True)


def run(*command):
    print("+", *command, flush=True)
    subprocess.run(command, cwd=ROOT, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--research", action="store_true",
                        help="增加云端实验表校验、120 票五策略本地回放和历史科研复核")
    args = parser.parse_args()
    node = shutil.which("node")
    if not node:
        parser.error("未找到 Node.js，请在当前终端检查 node --version")
    py = (sys.executable, "-B", "-X", "utf8")
    for key in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
        os.environ[key] = "1"
    os.environ.update(PYTHONHASHSEED="0", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
                      PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    for key in ("LY_RESEARCH_ARCHIVE", "PYTEST_ADDOPTS", "PYTHONPATH", "LOADAGENT_SOURCE_ROOT"):
        os.environ.pop(key, None)
    check_synthetic()
    run(*py, "datasets/enterprise/verify.py")
    run(*py, "datasets/four_direction/rebuild.py")
    run(*py, "experiments/linyi_lane_rules/build.py", "--check")
    run(*py, "-m", "pytest", "-q", "-rs", "-p", "no:cacheprovider",
        "tests/test_competition_run.py::test_builtin_order_source_is_tied_to_bytes",
        "tests/test_competition_run.py::test_single_strategy_archive_lifecycle",
        "tests/test_linyi_cargo_fit.py::test_team_replay_services",
        "tests/test_linyi_v21.py::test_team_network_lock",
        "tests/test_linyi_transfer_synthetic.py",
        *sorted(p.as_posix() for p in (ROOT / "tests").glob("test_warehouse_execution*.py")))
    run(node, "--test", "tests/linyi_lane_rules.test.mjs", "tests/test_linyi_demo.mjs")
    if args.research:
        run(*py, "-I", "-S", "research/check_delivery.py")
        run(*py, "-m", "experiments.linyi_public_case.reconcile")
        run(*py, "docs/sandcovery/results/verify.py")
        run(*py, "experiments/sandcovery/offline.py")
    print("团队环境校验通过", flush=True)


if __name__ == "__main__":
    main()
