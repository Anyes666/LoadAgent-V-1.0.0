from .archive import Run, read, dump, check
from .ingest import REG, DEPS, SPEC, dataset, shared
from .necessary import scan


def run():
    with Run("upper","windows",DEPS+["necessary.py","windows.py"],registration=REG) as r:
        paths=dataset(r)
        d=shared(paths)
        r.note("Upper bounds only. Keep expert and isolated freight outside every lot")
        out=scan(read(paths["history/EXT"]),read(paths["history/buses"]),d["model"],d["profiles"],
                 read(paths["groups"])["sender"],d["trucks"],SPEC)
        old={(x["scope"],x["length"]):x for x in read(paths["ceilings"])["results"]
             if x["side"]=="BARE" and x["clock"]=="EXT"}
        for x in out["results"]:
            if x["period"]=="REPLAY30" and x["scope"]=="STRICT":
                prior=old["ALL" if x["group"]=="STOP" else "SENDER",x["length"]]
                check(prior["windows"]==x["windows"] and x["tickets"]==prior["tickets"],"scope changed")
        dump(r.out/"upper.json",out)
        r.note("80 fixed scopes reported, no order set selected")


if __name__=="__main__":
    run()
