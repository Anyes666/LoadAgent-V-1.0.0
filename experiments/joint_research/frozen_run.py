"""Resume a sealed local joint-research batch without repeating a registered case."""
import argparse
import json
from pathlib import Path
from types import SimpleNamespace

from .budget import read_jsonl
from .runner import encoded,load,matrix,sha,source_snapshot


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("batch",type=Path)
    p.add_argument("--guard",type=int,default=90)
    args=p.parse_args()
    root=args.batch.resolve()
    frozen=load(root/"freeze.json")
    if source_snapshot(root)!=frozen["source"]:
        raise ValueError("当前求解代码与冻结快照不同；请从冻结工作区或快照恢复")
    ledger=read_jsonl(root/"budget.jsonl")
    unfinished={r["id"] for r in ledger if r["event"]=="start"}-{r["id"] for r in ledger if r["event"]=="end"}
    if unfinished:
        raise RuntimeError("存在待核对的运行进程：" + str(unfinished))
    for b in frozen["batches"]:
        path=root/(b+".json")
        for job in load(path):
            if frozen["cases"].get(job["id"])!=sha(encoded(job["spec"])):
                raise ValueError("冻结批次名单内容发生变化：" + b)
        code=matrix(SimpleNamespace(batch=root,matrix=path,group=b,guard=args.guard,final=True,resume=True,continue_on_error=True))
        if code:
            return code
    return 0


if __name__=="__main__":
    raise SystemExit(main())

