"""Recheck the exact frozen unit gauges, without changing a verifier or its tolerance."""
from experiments.linyi_cargo_evidence import combine, unit_probe
from .batch import Trial, HERE, ROOT, OLD, OLD_PIN, check, read, dump
from . import precision


def run(t):
    rows, units = t.base_data()
    selected, grouped, keys, labels = combine.select(rows,units)
    check(len(keys)==37 and len(selected)==74,"unexpected gauge cohort")
    evidence = read(t.pin("evidence_manifest",OLD/"manifest.json",OLD_PIN,"LY-CARGO-FIT-1.2 evidence"))
    path = "unit/unit_probe.json"
    frozen = read(t.pin("prior_gauges",ROOT.parent/evidence["private_output"]/path,evidence["private_hashes"][path]))
    t.m["stage"] = "original four-stage kernel"
    before = unit_probe.run_probe(t.private/"previous",keys)
    check(frozen["cases"]==before["cases"],"failed to reproduce archived individual gauges")
    old, old_map = combine.collapse(selected,grouped,keys,labels,before)
    t.m["stage"] = "half-mm kernel with original tolerance"
    after = precision.unit_probe(t.private/"corrected",keys)
    new, new_map = combine.collapse(selected,grouped,keys,labels,after)
    check([v["native"] for v in before["cases"]]==[v["native"] for v in after["cases"]],"kinematic times changed")
    check(all(v["label_delta_y_mm"]==0 and all(all(x==0 for x in p["source_delta_mm"]+p["destination_delta_mm"])
            and p["max_top_gap_mm"]==0 and p["min_rim_edge_margin_mm"]>=0
            for p in v["piece_results"]) for v in after["cases"]),"remaining position error")
    negatives = precision.unit_probe(t.private/"controls",[(400,320,202,2),(200,160,260,2)])
    a,b = negatives["cases"]
    check(negatives["passed"]==0 and a["native"]["failed_stage"]=="FILM"
          and any(p["min_rim_edge_margin_mm"]<0 for p in b["piece_results"]),"negative control escaped")
    check(before["passed"]==12 and after["passed"]==37 and sum(v["all_units_pass"] for v in old_map)==44
          and sum(v["all_units_pass"] for v in new_map)==74, "precision gate")
    dump(t.private/"mapping.json",{"previous":old_map,"corrected":new_map})
    dump(t.out/"comparison.json",dict(previous=old, corrected=new, same_native_service_s=True,
         replicated_prior_cases=True, negative_controls=["FILM_REJECTED","CUP_EDGE_REJECTED"],
         max_coordinate_gap_mm=0, original_verifiers=True, field_qualification=False))


if __name__=="__main__":
    with Trial("gauges","gauges",{"gauges":37,"control_count":2,"stages":list(unit_probe.STAGES),
               "tolerance":"frozen","mass_test":False},[HERE/"gauges.py",HERE/"precision.py",precision.TRACE]) as task:
        run(task)
