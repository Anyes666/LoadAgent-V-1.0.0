"""Single-controller recorder. The clock measures the complete child process including its children."""
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TZ = timezone(timedelta(hours=8))


def now():
    return datetime.now(TZ).isoformat(timespec="milliseconds")


def read_jsonl(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def append(path, record):
    with path.open("a", encoding="utf-8") as file:
        file.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")
        file.flush()
        os.fsync(file.fileno())


def timed(root, case, batch, args, *, guard=240, final=False):
    ledger = root/"budget.jsonl"
    rows = read_jsonl(ledger)
    if any(row["id"] == case for row in rows):
        raise ValueError("该运行已登记，请从检查点继续或新建有原因的重跑 ID：" + case)
    starts = {r["id"] for r in rows if r["event"] == "start"}
    ends = {r["id"] for r in rows if r["event"] == "end"}
    if starts - ends:
        raise RuntimeError("存在尚未结算的进程，请核对：" + repr(starts-ends))
    total = sum(r.get("seconds", 0) for r in rows)
    batch_total = sum(r.get("seconds", 0) for r in rows if r["batch"] == batch)
    if total+guard > (43200 if final else 43200-12960) or batch_total+guard > 3600:
        raise RuntimeError("本次运行的保守上界超过预留或批次上限")
    cmd = [sys.executable, "-B", "-X", "utf8", *args]
    append(ledger, {"event":"start","id":case,"batch":batch,"at":now(),"command":cmd,"guard_s":guard})
    start = time.perf_counter()
    code, status = 1, "FAILED"
    try:
        with (root/"logs"/(case+".log")).open("xb") as log:
            proc = subprocess.run(cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, timeout=guard,
                                  env={**os.environ, "OMP_NUM_THREADS":"1","OPENBLAS_NUM_THREADS":"1",
                                       "MKL_NUM_THREADS":"1","PYTHONDONTWRITEBYTECODE":"1"})
        code = proc.returncode
        status = "SUCCESS" if code == 0 else "FAILED"
    except subprocess.TimeoutExpired:
        code, status = 124, "TIMEOUT"
    finally:
        append(ledger, {"event":"end","id":case,"batch":batch,"at":now(),"seconds":time.perf_counter()-start,
                        "exit_code":code,"status":status})
    print(case, status, round(time.perf_counter()-start, 3), flush=True)
    return code

