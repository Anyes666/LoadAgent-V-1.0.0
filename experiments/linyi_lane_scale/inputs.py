"""Verified inputs. Only the release index can supply a DEV dataset."""
from .archive import HERE, read, check, digest

FREEZE="RUN_20261216_093153_freeze"
PIN="0ead45b27b289befe7657ee13dca148b41c6cbbd94645699fb57f06b36ad1e8c"
LOCK="c0d539519b481dcc735cd3c1bb3fdf297ffc8a02f152c3fced7fcfae82320c1d"


def sources(r=None,root=None):
    if root is None:
        r.seal(FREEZE,PIN,"freeze")
        index,lines=(r.get(FREEZE,n+".json") for n in ("lock","network"))
    else:
        index,lines=root/"lock.json",root/"network.json"
    check(digest(index)==LOCK,"study settings")
    lock=read(index)
    design=HERE/"design.json"
    check(lock["network"]==digest(lines) and lock["plan"]==digest(design)
          and lock["protocol"]==digest(HERE/"protocol.md"),"registered inputs")
    data={"design":read(design),"network":read(lines)}
    for path,h in lock["sources"].items():
        p=r.old(path) if root is None else root/path
        check(digest(p)==h,"source digest "+path)
        key=path[:-5].removeprefix("data/")
        check(key not in data,"ambiguous name")
        data[key]=read(p)
    return data
