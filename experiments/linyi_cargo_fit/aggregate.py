"""All public tables are counts or sums. Ticket files are written only to private storage."""
from collections import Counter, defaultdict
import csv
import json

from .coding import HINTS, RISK, ROUTES
from .inputs import PROFILES, check, lines
from .study import measures, meta_by, cells, CODEBOOK


def funnel(rows):
    stages = [
        ("普通品名且无取整标记",lambda r:r["basis"]=="generic_list" and not r["check"]["review_rounding"]),
        ("无品类或包装歧义提示",lambda r:r["narrow"]),
        ("可构造一托或多托",lambda r:r["check"]["built"]),
        ("等效单件不超50千克",lambda r:r["check"]["mass_ok"]),
        ("名义接触面完整",lambda r:r["check"]["face_ok"]),
        ("满足缠膜高度区间",lambda r:r["check"]["film_ok"]),
        ("托面及静态支承通过",lambda r:r["check"]["support_ok"]),
        ("整票暂存和车型必要条件通过",lambda r:r["check"]["group_ok"]),
        ("当前贴标坐标校验通过",lambda r:r["check"]["label_ok"]),
        ("另经抓放中心校验",lambda r:r["check"]["index_ok"]),
    ]
    result=[]
    for name, criterion in [("全部样本",lambda r:True)]+stages:
        previous=len(rows)
        rows=[r for r in rows if criterion(r)]
        result.append(dict(stage=name,loss=previous-len(rows),**measures(rows)))
    return result


def summary(inputs, rows, units, shapes, reference):
    x = cells(rows)
    dims = {}
    for profile in PROFILES:
        items = [t for t in shapes if t["profile"]==profile]
        no_model = sum(not any(not reasons for reasons in t["raw_screen"].values()) for t in items)
        by_type = {v:sum(not t["raw_screen"][v] for t in items) for v in inputs["vehicles"]}
        upstream = inputs["comparison"][profile]
        check(no_model==upstream["no_model_passes_filters"] and by_type==upstream["filters_per_model"]
              and sum(t["review_rounding"] for t in items)==upstream["rounding_review"],"archived vehicle screen")
        dims[profile] = dict(tickets=len(items),raw_none=no_model,raw_pass=by_type,
                rounding=sum(t["review_rounding"] for t in items), built=sum(t["built"] for t in items),
                units=sum(t["unit_count"] or 0 for t in items), nominal=sum(t["nominal_pack"] for t in items),
                strict=sum(t["strict_pack"] for t in items), ready=sum(t["hypothetical_ready"] for t in items),
                conditional=sum(t["route"]=="CONDITIONAL" for t in items),
                slots_over=sum(t["slots_ok"] is False for t in items))
    changes={k:measures([r for r in rows if r["changes"][k]]) for k in rows[0]["changes"]}
    check(changes["raw_any"]["tickets"]==inputs["comparison"]["filter_outcome_changed"],"instability mismatch")
    counter = defaultdict(dict)
    for tag,group in {"all":rows, "old":[r for r in rows if r["historic_screen"]],
                      "narrow":[r for r in rows if r["narrow"]]}.items():
        for issue in CODEBOOK:
            subset = [r for r in group if issue in r["check"]["issues"]]
            counter[tag][issue]=measures(subset)
    sub = [r for r in rows if r["check"]["built"]]
    pallet_stats = dict(tickets=len(sub),units=len(units),multi_tickets=sum(r["check"]["unit_count"]>1 for r in sub),
                        max_units=max(r["check"]["unit_count"] for r in sub),
                        unbuilt=measures([r for r in rows if not r["check"]["built"]]),
                        **{k:sum(u[k] for u in units) for k in
                           ("pieces","net_g","gross_g","declared_mm3","outer_mm3","piece_box_mm3","seat_mm2")})
    workloads = {}
    for method in ("work_pack","work_ready"):
        sel = [r for r in rows if r[method]]
        works = [r[method] for r in sel]
        workloads[method] = dict(**measures(sel),
            **{k:sum(w[k] for w in works) for k in ("pallets","fixed_total_s","ref_min_s","ref_max_s","seat_mm2")},
            steps={k:sum(w["fixed_s"][k] for w in works) for k in works[0]["fixed_s"]} if works else {},
            tare_assumed_g=sum(r["check"]["gross_g"]-r["weight_g"] for r in sel),
            gross_mm3=sum(r["check"]["gross_mm3"] for r in sel),item_box_mm3=sum(
                r["declared_mm3"]+r["check"]["residual_mm3"] for r in sel))
    lanes,points = {},{}
    for target,field,keys in [(lanes,"lane",sorted(set(inputs["nodes"].values()))),
                              (points,"stop",sorted(inputs["nodes"]))]:
        for key in keys:
            group=[r for r in rows if r[field]==key]
            target[key]=dict(**measures(group), points=len({r["stop"] for r in group}),
                unresolved=sum(r["basis"]=="unresolved" for r in group),old=sum(r["historic_screen"] for r in group),
                constructed=sum(r["check"]["built"] for r in group),narrow=sum(r["narrow"] for r in group),
                conditional=sum(r["work_pack"] is not None for r in group), ready=sum(r["work_ready"] is not None for r in group),
                verify=sum(bool(r["priority"]) for r in group))
    review = [r for r in rows if r["priority"]]
    result = dict(inputs=dict(n_labels=inputs["n_labels"],network_lanes=len(lanes),network_points=len(points),
                       represented_points=sum(v["tickets"]>0 for v in points.values()),forecast_clock_only=True),
                  totals=measures(rows),old=inputs["old_partition"],basis=meta_by(rows,"basis"),
                  routes=meta_by(rows,"route",ROUTES),family=meta_by(rows,"family"), hints=meta_by(rows,"hint",HINTS),
                  review_flags={k:measures([r for r in rows if k in r["flags"]]) for k in RISK},
                  flags_any=measures([r for r in rows if r["flags"]]),funnel=funnel(rows),cells=x,
                  profiles=dims,changes=changes,issues=counter,lanes=lanes,points=points,units=pallet_stats,
                  legacy_routes=meta_by([r for r in rows if r["historic_screen"]],"route",ROUTES),
                  possible_work=workloads,reference=reference, file_cases=meta_by(review,"priority",["A","B"]),
                  authority=dict(actual_coverage=None,observed_packaging=0,observed_clock=0,
                                 production=False,dispatched=0,solver_runs=0,physical_permissions=0))
    for label in ("basis","routes","family","hints","lanes","points"):
        check(all(sum(row[k] for row in result[label].values())==val for k,val in result["totals"].items()),
              "population totals "+label)
    check(sum(a["loss"] for a in result["funnel"])+result["funnel"][-1]["tickets"]==len(rows)
          and result["funnel"][-1]["tickets"]==workloads["work_pack"]["tickets"],"funnel mismatch")
    return result


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)+"\n",
                    encoding="utf-8")


def table(path,rows):
    with path.open("x", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


def export_public(out, s):
    save(out/"summary.json",s)
    save(out/"codebook.json",dict(headers=CODEBOOK,review=RISK,hints=HINTS,routes=ROUTES))
    t=out/"tables"
    t.mkdir()
    table(t/"funnel.csv", s["funnel"])
    table(t/"clock.csv",[dict(seed=key,**value) for key,value in s["files"]["clocks"]["per_seed"].items()])
    table(t/"history.csv",[dict(scope=k,**{label:row.get(label,0) for label in s["files"]["history"]["status_counts"]})
                            for k,row in s["files"]["by_group"].items()])
    table(t/"sensitivity.csv",[{k:v["tickets"] if isinstance(v,dict) else v for k,v in c.items()}
                                for c in s["sensitivity"]["grid"]])
    for lbl in ("basis","routes","family","hints","review_flags","legacy_routes","cells","changes","lanes","points"):
        labels={"routes":ROUTES,"legacy_routes":ROUTES,"hints":HINTS,"review_flags":RISK}.get(lbl,{})
        table(t/(lbl+".csv"), [dict(code=k, name=labels.get(k,k),**row) for k,row in s[lbl].items()])
    table(t/"profiles.csv", [dict(profile=k,**{c:v for c,v in row.items() if c!="raw_pass"},**row["raw_pass"])
                              for k,row in s["profiles"].items()])
    table(t/"issues.csv", [dict(cohort=group,code=code,name=CODEBOOK[code],**row)
                           for group,scope in s["issues"].items() for code,row in scope.items()])
    table(t/"teaching_steps.csv", [dict(step=k,**v) for k,v in s["reference"]["steps"].items()])
