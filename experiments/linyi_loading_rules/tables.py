from .archive import Run,read,dump,digest
from .cohorts import SPEC,origin,fleet,get
from .receipts import DEPS,book,PLAN,PREV,BATCH,LIMITS
from .exports import tables,payload,encode

FILES=DEPS+["receipts.py","exports.py","tables.py"]


def run():
    with Run("tables","tables",FILES,language="zh",coordinates="local mm") as r:
        f=book(r)
        data,records=origin(r)
        f["paired"]=read(r.get(BATCH,"paired.json"))
        detail=read(r.get(PREV,"visits.json"))
        opportunities=read(r.get(LIMITS,"windows.json"))
        ps,model,lots=get(data,"profiles model lots")
        drivers=fleet(data)
        rows={k:read(r.get(PLAN,k+".json")) for k in f["layouts"]}
        grid=tables(f,ps,records,drivers,rows,detail,opportunities)
        r.note("Formatting audit tables and matching individual interfaces")
        folder=r.private/"tables"
        folder.mkdir()
        sizes={}
        for key,v in grid.items():
            p=folder/key
            with p.open("xb") as handle:
                handle.write(encode(v))
            sizes[key]=dict(sha256=digest(p),rows=len(v)-1)
        feed=payload(f,SPEC,ps,model,records,drivers,rows,lots,detail,grid)
        dump(r.private/"feed.json",feed,True)
        out=dict(files=sizes,rows=sum(v["rows"] for v in sizes.values()),pages=4,
                 feed=digest(r.private/"feed.json"),embedded=len(feed["exports"]))
        dump(r.out/"tablebook.json",out)
        r.note(f'{len(sizes)} tables / {out["rows"]} body rows')


if __name__=="__main__":
    run()
