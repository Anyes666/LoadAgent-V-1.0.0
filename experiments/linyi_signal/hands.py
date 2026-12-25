"""Synthetic pairs with identical observable prefixes and different futures."""
from experiments.linyi_rolling_v1.examples import single_boxes
from experiments.linyi_transfer.hands import examples as previous
from experiments.linyi_public_fifo.inputs import require


def examples():
    d=dict(previous())
    small=[(60,w,10,1000) for w in (14,4,14)]
    d["low_quiet"]=single_boxes(small[:2],quota=2,catalog=small),(1000,13500)
    d["low_wave"]=single_boxes(small,quota=2,catalog=small),(1000,13500,16500)
    full=[(60,w,30,1000) for w in (14,4,14)]
    d["high_quiet"]=single_boxes(full[:2],quota=2,catalog=full),(1000,13500)
    d["high_wave"]=single_boxes(full,quota=2,catalog=full),(1000,13500,16500)
    goods=[(60,w,30,1000) for w in (5,20,7,5,13,12,1)]
    base=goods[:5]
    d["reduce_quiet"]=single_boxes(base,quota=3,catalog=goods),(0,)*5
    d["reduce_wave"]=single_boxes(base+[goods[5]],quota=3,catalog=goods),(0,)*5+(18000,)
    d["protect_wave"]=single_boxes(base+2*[goods[6]],quota=3,catalog=goods),(0,)*5+(17700,17800)
    return d


def actions(events):
    return [(e["action"],e["sent"],e.get("exit")) for e in events]


def strip(e):
    return dict(action=e["action"],sent=e["sent"],layout=e.get("layout"),why=e["why"],details=e["details"],
                queries=[(x["scope"],x["tickets"],x["result"]["verdict"]) for x in e["queries"]])


def assertions(rows):
    for arm in ("R","V","D","L","J"):
        for u,v in (("low_quiet","low_wave"),("high_quiet","high_wave"),("reduce_quiet","reduce_wave"),
                    ("reduce_quiet","protect_wave")):
            require([strip(e) for e in rows[u][arm][:2]]==[strip(e) for e in rows[v][arm][:2]],
                    "uses hidden continuation")
    def loads(k,a):
        return [e["sent"] for e in rows[k][a] if e["sent"]]
    for a in ("D","J"):
        require(loads("low_quiet",a)==[[1],[2]] and rows["low_quiet"][a][1]["why"]=="ADVANCE",
                "unseen low boxes")
        require(loads("low_wave",a)==[[1],[2,3]],"low-box continuation")
    require(loads("low_quiet","V")==[[1,2]] and loads("low_wave","V")==[[1,2],[3]]
            and loads("high_quiet","V")==[[1],[2]],"physical decision difference")
    for a in ("L","J"):
        require(loads("reduce_quiet",a)==[[1,2],[3,4,5]] and loads("reduce_wave",a)==[[1,2],[3,4,5],[6]]
                and rows["protect_wave"][a][2]["why"]=="HONOR_PLEDGE","second-load protection")
    require(loads("reduce_quiet","R")==[[1,3,4],[2],[5]]
            and loads("reduce_wave","R")==[[1,3,4],[2],[5,6]],"rescue comparison")
