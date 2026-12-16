"""Study cells and reporting denominators. The route is for evidence collection, never a dispatch."""
from collections import Counter, defaultdict


from .coding import code, route, ROUTES, RISK, HINTS
from .inputs import PROFILES, CONTRACT, check
from .physics import assess, work

UNOBSERVED = ("unit_mapping", "physical_package", "article_mm", "max_piece_g", "packed_mass_includes_tare",
              "pallet_present", "pallet_spec", "film", "top_surface", "fragility", "stack_permission",
              "allowable_orientation", "center_of_mass", "securement", "equipment_approval", "actual_scan",
              "warehouse_dwell_s", "transport_s", "actual_route", "load_time", "unload_time", "suitability")
MISSING = {k:None for k in UNOBSERVED}
CODEBOOK = {
    "BASE":"单件底面超界", "HEIGHT":"含托高度超通用限值", "UNIT_MASS":"单件与托材合重超界",
    "PIECE_MASS":"等效单件超过50千克", "FACE":"接触面尺寸不足", "FILM_LOW":"含托高度低于353毫米",
    "FILM_HIGH":"含托高度超过1055毫米", "DECK_EDGE":"按整数坐标存在越边", "SUPPORT":"静态支承余量非正",
    "NEST_PARTIAL":"组托过程支承余量非正", "SLOTS":"整票超7个暂存位", "NO_VEHICLE_SCREEN":"四车型均未过必要条件",
    "PRECISION":"贴标校验相差半毫米或一毫米", "INDEX":"取放中心校验相差半毫米",
}
BOUNDARY = {
    "ENVELOPE":"当前等效规格不能落入标准托",
    "HANDLING":"未通过模拟抓取条件",
    "FILM":"当前推演高度在缠膜行程之外",
    "BALANCE":"静态支承检查未通过",
    "GROUP":"整票暂存或车型必要条件不满足，不自动分车",
    "PRECISION":"抓放或贴标的坐标口径不同，不能推断实体设备失效",
    "CONDITIONAL":"仅作为模型静态候选，缺少实物和系固证据",
}


def measures(rows):
    return dict(tickets=len(rows),pieces=sum(r["pieces"] for r in rows),grams=sum(r["weight_g"] for r in rows),
                declared_mm3=sum(r["declared_mm3"] for r in rows))


def meta_by(rows,field,keys=None):
    groups=defaultdict(list)
    for r in rows:
        groups[r[field]].append(r)
    return {key:measures(groups.get(key, [])) for key in (sorted(groups) if keys is None else keys)}


def differ(entries):
    return len(set(entries)) > 1


def build(inputs, reference):
    records, units, shapes, lineage = [], [], [], []
    old = Counter()
    old_ids = set()
    for key, alias in inputs["alias"].items():
        order = inputs["orders"][key]
        cargo = inputs["shapes"]["base"][key]
        ev = code(order["name_for_rules"], cargo)
        detail = {}
        base_units = None
        for profile in PROFILES:
            c = inputs["shapes"][profile][key]
            checks, parts = assess(c,inputs["equipment"],inputs["vehicles"],inputs["scene"]["geom"]["slotLimit"])
            detail[profile] = dict(checks, mm=c["mm"], template=c["template"], residual_mm3=c["residual_mm3"],
                                   review_rounding=c["review_rounding"], route=route(ev,c,checks))
            shapes.append(dict(ticket=alias, profile=profile, **detail[profile]))
            if profile == "base":
                base_units = parts
        b = detail["base"]
        if cargo["basis"] != "unresolved":
            check(all(v==b for v in detail.values()),"unintended shape substitution")
        old[b["legacy"]] += 1
        if b["legacy"] == "included":
            old_ids.add(key)
            hist = inputs["old_units"][key]
            check(len(base_units)==1 and hist["pieces"] == cargo["pieces"] and hist["article_mm"] == cargo["mm"]
                  and hist["weight_g"] == base_units[0]["gross_g"] and hist["outer_mm3"]==base_units[0]["outer_mm3"],
                  "legacy unit mismatch")
        units.extend(dict(ticket=alias, same_vehicle_group=alias, profile="base", article_mm=b["mm"],
                          execution_permission=False, **unit) for unit in base_units)
        lineage.append(dict(ticket=alias, **inputs["refs"][key]))
        vlist = list(inputs["vehicles"])
        raw_pass = lambda profile: tuple(not detail[profile]["raw_screen"][v] for v in vlist)
        group_pass = lambda profile: tuple(not detail[profile]["grouped_screen"][v] for v in vlist
                                             ) if detail[profile]["built"] else None
        changes = {
            "raw_vehicle":differ(raw_pass(p) for p in PROFILES),
            "raw_reasons":differ(tuple(tuple(detail[p]["raw_screen"][v]) for v in vlist) for p in PROFILES),
            "raw_any":differ(any(raw_pass(p)) for p in PROFILES),
            "built":differ(t["built"] for t in detail.values()),
            "count":differ(t["unit_count"] for t in detail.values() if t["built"]),
            "grouped_vehicle":differ(group_pass(p) for p in PROFILES),
            "group_pass_when_built":differ(group_pass(p) for p in PROFILES if detail[p]["built"]),
            "nominal":differ(t["nominal_pack"] for t in detail.values()),
            "strict":differ(t["strict_pack"] for t in detail.values()),
            "ready":differ(t["hypothetical_ready"] for t in detail.values()),
        }
        narrow = cargo["basis"]=="generic_list" and not ev["flags"] and ev["hint"]=="PLAIN" and not cargo["review_rounding"]
        check((b["route"]=="CONDITIONAL") == (narrow and b["strict_pack"]), "evidence precedence")
        mass_floor = cargo["weight_g"] > cargo["pieces"] * inputs["equipment"]["carton_max_g"]
        group_capacity = inputs["equipment"]["gross_g"]-inputs["equipment"]["pallet_g"]-inputs["equipment"]["wrap_g"]
        lower_bound = (cargo["weight_g"] + group_capacity-1)//group_capacity
        check(mass_floor == (not b["mass_ok"]) and (not b["built"] or lower_bound <= len(base_units)), "mass bound")
        rec = dict(ticket=alias,lane=cargo["lane"],stop=cargo["stop"],pieces=cargo["pieces"],weight_g=cargo["weight_g"],
                   declared_mm3=cargo["declared_mm3"],opened=order["opened"],same_department=order["same_department"],
                   source="F11", scan_estimate=cargo["scan_proxy"],clock_source=cargo["clock_source"],
                   basis=cargo["basis"], mass_groups=cargo["mass_groups"], evidence=ev, family=ev["family"],
                   hint=ev["hint"], flags=ev["flags"], route=b["route"],narrow=narrow, check=b,
                   ticket_one_vehicle=True, planned_vehicle=None, historic_screen=key in inputs["old_keys"],
                   work_pack=work(base_units,reference) if narrow and b["strict_pack"] else None,
                   work_ready=work(base_units,reference,True) if narrow and b["hypothetical_ready"] else None,
                   assumed_scenario="fixed-grid-v1", model_version=CONTRACT["version"], release=False,
                   actual=MISSING.copy(), evidence_limit=ev["check"]+("，"+BOUNDARY[b["route"]] if b["route"] in BOUNDARY else ""),
                   changes=changes,mass_lower_bound=lower_bound,
                   profile_units=[t["unit_count"] for t in detail.values()],
                   nominal_paths=[t["nominal_pack"] for t in detail.values()],
                   strict_paths=[t["strict_pack"] for t in detail.values()],
                   ready_paths=[t["hypothetical_ready"] for t in detail.values()])
        records.append(rec)
    check(old_ids==inputs["old_keys"] and dict(old)==inputs["old_partition"], "legacy membership drift")
    check(len(records)==len(lineage)==CONTRACT["sample"] and len(shapes)==len(records)*len(PROFILES),"records")
    return records,units,shapes,lineage


def priorities(rows):
    """Purposive evidence collection, deliberately not a statistical validation set."""
    ids = defaultdict(list)
    def add(subset, n, why, key):
        for r in sorted(subset, key=key)[:n]:
            ids[r["ticket"]].append(why)
    by_volume = lambda r:(-r["declared_mm3"], r["ticket"])
    by_mass = lambda r:(-r["weight_g"], r["ticket"])
    for name in sorted({r["route"] for r in rows}):
        add([r for r in rows if r["route"]==name],CONTRACT["controls"]["verification_cases_per_route"],
            "去向覆盖",by_volume)
    for lane in sorted({r["lane"] for r in rows}):
        add([r for r in rows if r["lane"]==lane],CONTRACT["controls"]["verification_cases_per_lane"],
            "线路覆盖",by_mass)
    for name in ("raw_vehicle","nominal","strict","built","count"):
        add([r for r in rows if r["changes"][name]],3,"外形敏感-"+name,by_volume)
    for flag in RISK:
        add([r for r in rows if flag in r["flags"]],2,"品类-"+flag,by_volume)
    for route in ("CONDITIONAL","PRECISION"):
        add([r for r in rows if r["route"]==route],len(rows),"候选及界面全核",by_volume)
    for issue in ("FILM_LOW","FILM_HIGH"):
        add([r for r in rows if r["narrow"] and issue in r["check"]["issues"]],2,issue,
            lambda r:(min(abs(353-r["check"]["gross_height_mm"]),abs(1055-r["check"]["gross_height_mm"])),r["ticket"]))
    for r in rows:
        r["verify_reasons"]=ids.get(r["ticket"],[])
        r["priority"]=("A" if r["route"] in ("CONDITIONAL","PRECISION") else "B") if r["verify_reasons"] else None
    return {a:sum(r["priority"]==a for r in rows) for a in ("A","B")}


def cells(rows):
    """Every subset uses the original ticket denominator, never just known or successfully built rows."""
    output={}
    def select(name,func):
        matches=[r for r in rows if func(r,r["check"])]
        output[name]={**measures(matches), "model_units":sum(r["check"]["unit_count"] or 0 for r in matches),
                      "unbuilt_tickets":sum(not r["check"]["built"] for r in matches)}
        return matches
    select("ALL", lambda r,b:True)
    select("POINT8", lambda r,b:b["point8"])
    select("GENERIC",lambda r,b:r["basis"]=="generic_list" and not b["review_rounding"])
    for multi in (False,True):
        for broad in (False,True):
            for group in (False,True) if multi else (False,):
                select(("MULTI" if multi else "ONE")+("_ALL" if broad else "_8")+("_GROUP" if group else ""),
                       lambda r,b:b["pack_multi"] and (multi or b["unit_count"]==1) and (broad or b["point8"])
                       and (not group or b["group_ok"]))
    old = select("LEGACY",lambda r,b:r["historic_screen"])
    select("LEGACY_FILM",lambda r,b:r["historic_screen"] and b["film_ok"])
    select("LEGACY_NOMINAL",lambda r,b:r["historic_screen"] and b["nominal_pack"])
    select("LEGACY_STRICT",lambda r,b:r["historic_screen"] and b["strict_pack"])
    select("LEGACY_NARROW",lambda r,b:r["historic_screen"] and r["narrow"])
    select("LEGACY_NEW",lambda r,b:r["historic_screen"] and r["route"]=="CONDITIONAL")
    for name,fun in (("LABEL_PASS",lambda b:b["label_ok"]), ("INDEX_PASS",lambda b:b["index_ok"]),
                     ("BOTH_FAIL",lambda b:not b["index_ok"] and not b["label_ok"]),
                     ("INDEX_ONLY_FAIL",lambda b:not b["index_ok"] and b["label_ok"]),
                     ("LABEL_ONLY_FAIL",lambda b:b["index_ok"] and not b["label_ok"])):
        select(name,lambda r,b:r["narrow"] and b["nominal_pack"] and fun(b))
    select("OLD_ONLY",lambda r,b:r["historic_screen"] and r["route"]!="CONDITIONAL")
    select("NEW_ONLY",lambda r,b:not r["historic_screen"] and r["route"]=="CONDITIONAL")
    select("LEGACY_ALL_NOMINAL",lambda r,b:b["pack_multi"] and b["unit_count"]==1 and b["nominal_pack"])
    for name,token in (("BUILT","built"), ("NOMINAL","nominal_pack"),("STRICT","strict_pack"),("READY","hypothetical_ready")):
        select("SHADOW_"+name,lambda r,b:b[token])
        select("NARROW_"+name,lambda r,b:r["narrow"] and b[token])
    select("READY_EXTRA",lambda r,b:r["narrow"] and b["hypothetical_ready"] and not b["strict_pack"])
    select("READY_EXTRA_NONPRECISION",lambda r,b:r["narrow"] and b["hypothetical_ready"] and not b["nominal_pack"])
    select("UNRESOLVED_NOMINAL",lambda r,b:r["basis"]=="unresolved" and b["nominal_pack"])
    select("ALL_MASS_BOUND",lambda r,b:not b["mass_ok"])
    select("SLOTS_MASS_BOUND",lambda r,b:r["mass_lower_bound"]>7)
    select("SAME_DEPT",lambda r,b:r["same_department"])
    select("SAME_DEPT_CAND",lambda r,b:r["same_department"] and r["route"]=="CONDITIONAL")
    select("VERIFY",lambda r,b:r["priority"])
    for name in ("nominal","strict","ready"):
        select("STABLE_"+name.upper(),lambda r,b:all(r[name+"_paths"]))
        select("UNSTABLE_"+name.upper(),lambda r,b:any(r[name+"_paths"]) and not all(r[name+"_paths"]))
    check(output["ONE_8"]==output["LEGACY"] and len(old)==38,"baseline cell")
    return output
