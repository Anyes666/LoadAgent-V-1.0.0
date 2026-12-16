"""Read-only validation of the controlled workbook against its immutable research batch."""
from __future__ import annotations
import sys
from collections import Counter,defaultdict
from math import isclose
from pathlib import Path
from zipfile import ZipFile
import openpyxl
from .inputs import ROOT,PRIVATE,digest,lines,read,check


def compare(found,expected,label):
    check(len(found)==len(expected), "length "+label)
    for actual,stored in zip(found,expected):
        if type(stored) in (float,int):
            check(type(actual) in (float,int) and isclose(actual,stored,abs_tol=1e-10),"numeric "+label)
        else:
            check(actual==stored,"value "+label)


def check_xlsx(batch, workbook):
    path=Path(workbook).resolve()
    check(path.is_relative_to(PRIVATE.resolve()),"controlled area required")
    root=ROOT/"artifacts/linyi_cargo_fit"/batch
    m=read(root/"manifest.json")
    check(m["run_id"]==batch and m["status"]=="SUCCESS","run status")
    v=ROOT.parent/m["private_output"]
    check(all(digest(v/k)==h for k,h in m["private_hashes"].items()),"controlled evidence drift")
    with ZipFile(path) as raw:
        check(raw.testzip() is None and not any(s.startswith("xl/externalLinks/") for s in raw.namelist()),
              "zip or external reference")
    ts=list(lines(v/"tickets.jsonl"))
    ref={r["ticket"]:r for r in ts}
    rc=read(root/"codebook.json")["routes"]
    wb=openpyxl.load_workbook(path,data_only=True)
    counts={}
    def tab(name):
        sheet=wb[name]
        check(sheet.freeze_panes=="C7" and len(sheet.tables)==1,"frozen header "+name)
        table=next(iter(sheet.tables.values()))
        check(table.autoFilter and table.autoFilter.ref==table.ref and table.ref.endswith(str(sheet.max_row)),
              "table boundary "+name)
        count=sheet.max_row-6
        counts[name]=count
        yield from sheet.iter_rows(min_row=7,min_col=2,values_only=True)
    check(len(wb.sheetnames)==9 and batch in wb["研究概览"]["B5"].value,"workbook identity")
    yn=lambda t:"是" if t else "否"
    for cells,r in zip(tab("运单核查"),ts,strict=True):
        b=r["check"]
        compare(cells[:8],(r["ticket"],r["lane"],r["stop"],r["pieces"],r["weight_g"]/1000,
                r["declared_mm3"]/1e9,rc[r["route"]],r["priority"]),"bill")
        expect=[r["historic_screen"],r["narrow"],r["narrow"] and b["nominal_pack"],r["route"]=="PRECISION",
                r["work_pack"],r["work_ready"]]
        compare(cells[12:18],[yn(f) for f in expect],"ticket classes")
        compare(cells[18:29],[r["scan_estimate"][11:19],*b["mm"],b["max_piece_g"]/1000,
                b["gross_height_mm"],*r["profile_units"],b["label_error_mm"],b["min_margin_mm"]],"geometry")
        compare(cells[33:36],[b["unbuilt_pieces"],b["center_x_mm"],b["center_y_mm"]],"coordinate offsets")
    for cells,u in zip(tab("子托明细"),lines(v/"pallets.jsonl"),strict=True):
        compare(cells,[u["ticket"],u["unit"],u["first"],u["last"],u["pieces"],u["net_g"]/1000,
            u["gross_g"]/1000,u["declared_mm3"]/1e9,u["gross_height_mm"],u["outer_mm3"]/1e9,
            u["cx_mm"],u["cy_mm"],u["min_margin_mm"],rc[ref[u["ticket"]]["route"]],
            ref[u["ticket"]]["check"]["label_error_mm"]],"pallet")
    hcodes={"IN_RANGE_BOTH":"两项在区间内","OUTSIDE_EITHER":"至少一项在区间外","LOW_SUPPORT":"同名不足20票",
            "NO_REFERENCE":"无有效同名","INVALID_CURRENT":"本票量值缺失"}
    for cells,r in zip(tab("同名参照"),ts,strict=True):
        h=r["history"]
        compare(cells[:7],[r["ticket"],hcodes[h["status"]],h["same_name_waybills"],h["usable_reference_waybills"],
                r["weight_g"]/1000/r["pieces"],*(h["weight_kg_per_piece_p05_p95"] or [None,None])],"weight interval")
        compare(cells[8:11],[r["declared_mm3"]/1e9/r["pieces"],
                *(h["volume_m3_per_piece_p05_p95"] or [None,None])],"volume interval")
        check(cells[13]=="原行一致","lineage label")
    for cells,r in zip(tab("估计时刻"),ts,strict=True):
        compare(cells,[r["ticket"],r["opened"][11:19],*[s[11:19] for s in r["estimated_times"]],
                *[yn(f) for f in r["estimated_in_shift"]],yn(len(set(r["estimated_in_shift"]))>1),
                yn(r["work_pack"]),r["check"]["unit_count"],r["stop"]],"time columns")
    group=sorted((r for r in ts if r["priority"]),key=lambda r:(r["priority"],r["ticket"]))
    for cells,r in zip(tab("重点案例"),group,strict=True):
        compare(cells[:6],[r["ticket"],r["priority"],r["lane"],rc[r["route"]],hcodes[r["history"]["status"]],
                           r["check"]["unit_count"]],"case selection")
    for cells,r in zip(tab("工序工时"),[r for r in ts if r["work_ready"]],strict=True):
        a,b=r["work_pack"],r["work_ready"]
        seq=("DWS","ISSUE","ASSEMBLE","RECYCLE","FILM","RELEASE")
        compare(cells,[r["ticket"],rc[r["route"]],r["pieces"],r["check"]["unit_count"],r["check"]["seat_mm2"]/1e6,
              *[(a["fixed_s"][x] if a else None) for x in seq],
              *[w[k] if w else None for w in (a,b) for k in ("fixed_total_s","ref_min_s","ref_max_s")]],"effort")
    grid=defaultdict(dict)
    for x in lines(v/"shape_grid.jsonl"):
        grid[x["ticket"]][x["depth_pct"],x["width_pct"]]=x["nominal"]
    check(len(grid)==94,"expected review cases")
    for cells,r in zip(tab("尺寸扰动"),[r for r in ts if r["narrow"]],strict=True):
        values=[yn(v) for _,v in sorted(grid[r["ticket"]].items())]
        compare(cells[5:14],values,"shape grid")
        compare(cells[2:5],[values.count("是"),values[4],yn(r["work_pack"])],"grid summary")
    check(all(all(row) for row in tab("规则说明")),"glossary completeness")
    sheet=wb["研究概览"]
    selected=[ts,[r for r in ts if r["historic_screen"]],[r for r in ts if r["narrow"]],
              [r for r in ts if r["narrow"] and r["check"]["nominal_pack"]],
              [r for r in ts if r["route"]=="PRECISION"],[r for r in ts if r["work_pack"]],[r for r in ts if r["work_ready"]]]
    for i,subset in enumerate(selected,7):
        compare([sheet[f"{c}{i}"].value for c in "CDEFG"], [len(subset),len(subset)/len(ts),
                sum(r["pieces"] for r in subset),sum(r["weight_g"] for r in subset)/1000,
                sum(r["declared_mm3"] for r in subset)/1e9],"cover cohort")
    h=Counter(r["history"]["status"] for r in ts)
    n=h["IN_RANGE_BOTH"]+h["OUTSIDE_EITHER"]
    compare([sheet[f"{c}16"].value for c in "CDEFG"], [n,n/len(ts),h["IN_RANGE_BOTH"],h["OUTSIDE_EITHER"],len(ts)-n],
            "cover historical comparison")
    wb.close()
    return dict(file_sha256=digest(path),batch=batch,worksheets=9,tables=counts,checked_cover_formula_caches=40,
                checked_sensitivity_cells=846,external_links=0,status="PASS")


if __name__=="__main__":
    import json
    print(json.dumps(check_xlsx(*sys.argv[1:]),ensure_ascii=False,indent=2))
