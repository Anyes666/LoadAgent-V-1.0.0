"""Isolated admission, checkpoints and result export for P1-D."""

from datetime import datetime
from pathlib import Path
from time import perf_counter
import sys
import traceback

import shapely

from .admission import P0_HASHES, file_hash, load_p0, read, require
from .capacity import CapacityEngine
from .capacity_inputs import SCHEMA, admit_routes, normalize
from .capacity_report import capacity_audit, write_lines
from .engine import canonical


def run_capacity(args, started, journal_type, write_json, source_hashes, tz):
    output=args.output.resolve()
    require(not output.exists(),"RUN_OUTPUT_ALREADY_EXISTS")
    output.mkdir(parents=True)
    clock_limit=300
    journal=None
    try:
        normalized=normalize(args.request,args.workbook,args.p0,args.equipment)
        p0=load_p0(args.p0)
        slots,routes=admit_routes(normalized,p0)
        input_path=output/"normalized_inputs.json"
        write_json(input_path,normalized)
        external_source=Path(__file__).resolve().parents[1]/"dispatch_inputs.py"
        manifest={"schema":"warehouse-capacity-run-v1","scope":"P1-D","basis":"ISOLATED_SIMULATION",
                  "run_id":output.name,"p0":str(args.p0.resolve()),"input_schema":SCHEMA,
                  "normalized_sha256":file_hash(input_path),"p0_hashes":P0_HASHES,"input_sha256":normalized["input_sha256"],
                  "policy":normalized["policy"],"equipment":normalized["equipment_fixture"]["equipment"],
                  "source_sha256":source_hashes(),"external_source_sha256":{"dispatch_inputs.py":file_hash(external_source)},
                  "python":sys.version.split()[0],"shapely":shapely.__version__,
                  "command":[sys.executable,"-B","-m","warehouse_execution",*sys.argv[1:]],
                  "wall_limit_seconds":clock_limit,"created_at":datetime.now(tz).isoformat(timespec="seconds")}
        write_json(output/"manifest.json",manifest)
        write_json(output/"route_admission.json",routes)
        # End the execution slice early enough to replay and save a consistent checkpoint.
        deadline=started+clock_limit-35
        engine=CapacityEngine(normalized,p0[0],slots,p0[2],routes,deadline)
        journal=journal_type(output/"ledger.sqlite3",engine.new_state())
        while perf_counter()<deadline:
            state=journal.snapshot()
            if state["status"]!="RUNNING":
                break
            journal.advance(engine,state["step"])
        state,events=journal.replay()
        summary,orders,fleet,pieces,intervals=capacity_audit(engine,state,events)
        write_lines(output/"events.jsonl",events)
        write_lines(output/"pieces.jsonl",pieces)
        write_json(output/"orders.json",orders)
        write_json(output/"vehicles.json",fleet)
        write_json(output/"tasks.json",state["view"]["tasks"])
        write_json(output/"b2.json",state["view"]["b2"])
        write_json(output/"resource_intervals.json",intervals)
        write_json(output/"state.json",state["view"])
        summary["wall_seconds"]=round(perf_counter()-started,3)
        summary["finished_within_wall_limit"]=summary["wall_seconds"]<=clock_limit
        if summary["status"]=="COMPLETE" and not summary["finished_within_wall_limit"]:
            summary["status"]="WALL_LIMIT_EXCEEDED"
        write_json(output/"summary.json",summary)
        print(canonical(summary))
        return 0 if summary["status"]=="COMPLETE" else 2
    except Exception as exc:
        failure={"status":"FAILED","phase":"ADMISSION" if journal is None else "EXECUTION_OR_AUDIT",
                 "error":str(exc),"wall_seconds":round(perf_counter()-started,3),"traceback":traceback.format_exc()}
        if journal is not None:
            state=journal.snapshot()
            seq=journal.db.execute("SELECT COALESCE(MAX(seq),0) FROM event").fetchone()[0]
            failure["last_checkpoint"]={"step":state["step"],"logical_at":state["now"],"arrival_cursor":state["cursor"],"events":seq}
        write_json(output/"failure.json",failure)
        print(canonical({"status":"FAILED","error":str(exc)}))
        return 1
    finally:
        if journal is not None:
            journal.db.close()

