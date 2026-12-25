"""Build and check a task-only patch from the local isolated worktree."""
import argparse
import hashlib
import json
import subprocess
import tempfile
import zipfile
from pathlib import Path

from .budget import ROOT
from .runner import filehash,load


def git(args, cwd=ROOT, ok=(0,)):
    call=subprocess.run(["git","-c","core.quotepath=false",*args],cwd=cwd,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    if call.returncode not in ok:
        raise RuntimeError(call.stderr.decode("utf-8","replace"))
    return call.stdout


def build(root):
    base=git(["rev-parse","HEAD"]).decode().strip()
    tracked=["backend.py","warehouse_execution/competition_docks/economic_20h/batch_pack.py",
             "warehouse_execution/competition_docks/economic_20h/loading_sequence.py"]
    patterns=("workbench/joint_research/*.py","experiments/joint_research/*.py",
              "experiments/joint_research/requirements.txt","reference/joint_research/*.json",
              "tests/test_joint_*.py","docs/research/joint_v12/*.md")
    fresh=sorted({p.relative_to(ROOT).as_posix() for pattern in patterns for p in ROOT.glob(pattern)})
    out=root/"delivery"
    out.mkdir(exist_ok=True)
    delta=git(["diff","--binary",base,"--",*tracked])
    for rel in fresh:
        delta+=git(["diff","--no-index","--binary","--","/dev/null",rel],ok=(0,1))
    patch=out/"joint-research.patch"
    patch.write_bytes(delta)
    # Check applicability against the actual base blobs in a disposable directory.
    with tempfile.TemporaryDirectory(prefix="loadagent-joint-review-") as name:
        target=Path(name)
        for rel in tracked:
            path=target/rel
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(git(["show",base+":"+rel]))
        git(["apply","--check","--whitespace=nowarn",str(patch.resolve())],cwd=target)
    members={rel:filehash(ROOT/rel) for rel in tracked+fresh}
    bundle=out/"joint-research-source.zip"
    with zipfile.ZipFile(bundle,"w",compression=zipfile.ZIP_DEFLATED,compresslevel=5) as z:
        for path in sorted(members):
            z.write(ROOT/path,path)
    manifest=dict(base=base,solver_sha256=load(root/"freeze.json")["source"],patch_applies=True,
                  archive_scope="task source, model, tests, runbooks; excludes all business and run data",
                  files=members,patch_sha256=filehash(patch),bundle_sha256=filehash(bundle))
    (out/"source-files.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding="utf-8")
    print("patch check passed",len(members),"files",manifest["patch_sha256"])


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("batch",type=Path)
    build(p.parse_args().batch.resolve())

