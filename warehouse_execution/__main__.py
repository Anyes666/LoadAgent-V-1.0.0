"""SQLite journal and the isolated run, resume and replay entry points."""

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import sys
from time import perf_counter

import shapely

from .anomaly import SCHEMA as ANOMALY_SCHEMA, AnomalyEngine, preflight_anomalies
from .admission import P0_HASHES, file_hash, load_p0, preflight, read, require
from .dual import SCHEMA as DUAL_SCHEMA, DualDockEngine
from .dual_admission import preflight_dual
from .engine import FixtureEngine, apply, canonical, checksum, conservation, initial_view

TZ=timezone(timedelta(hours=8))


def write_json(path, value):
    temporary=path.with_name(path.name+".tmp")
    temporary.write_text(json.dumps(value,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    temporary.replace(path)


def source_hashes():
    return {f.name:file_hash(f) for f in sorted(Path(__file__).parent.glob("*.py"))}


class Journal:
    def __init__(self,path,initial=None,*,read_only=False):
        if initial is None:
            require(path.is_file(),"RUN_JOURNAL_MISSING")
        if read_only:
            self.db=sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)
        else:
            self.db=sqlite3.connect(path)
        if initial is not None:
            with self.db:
                self.db.executescript("""
                    CREATE TABLE snapshot (id INTEGER PRIMARY KEY CHECK(id=1), body TEXT NOT NULL, hash TEXT NOT NULL);
                    CREATE TABLE event (seq INTEGER PRIMARY KEY, body TEXT NOT NULL, hash TEXT NOT NULL);
                    CREATE TABLE command (id TEXT PRIMARY KEY, request_hash TEXT NOT NULL, response TEXT NOT NULL);
                """)
                self.db.execute("INSERT INTO snapshot VALUES(1,?,?)",(canonical(initial),checksum(initial)))

    def snapshot(self):
        body,expected=self.db.execute("SELECT body,hash FROM snapshot WHERE id=1").fetchone()
        state=json.loads(body)
        require(checksum(state)==expected,"SNAPSHOT_HASH_MISMATCH")
        return state

    def advance(self,engine,expected_step,inject=None,*,command_id=None):
        request={"step":expected_step}
        command=command_id if command_id is not None else f"STEP-{expected_step:06d}"
        require(isinstance(command,str) and bool(command.strip()),"INVALID_COMMAND_ID")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            old=self.db.execute("SELECT request_hash,response FROM command WHERE id=?",(command,)).fetchone()
            if old is not None:
                require(old[0]==checksum(request),"COMMAND_CONTENT_CONFLICT")
                return json.loads(old[1])
            state=self.snapshot()
            require(state["step"]==expected_step and state["status"]=="RUNNING","STALE_EXECUTION_CURSOR")
            events=engine.step(state)
            seq=self.db.execute("SELECT COALESCE(MAX(seq),0) FROM event").fetchone()[0]
            for event in events:
                seq+=1
                event.update(sequence=seq,event_id=f"WH-{seq:07d}")
                self.db.execute("INSERT INTO event VALUES(?,?,?)",(seq,canonical(event),checksum(event)))
            state["step"]+=1
            self.db.execute("UPDATE snapshot SET body=?,hash=? WHERE id=1",(canonical(state),checksum(state)))
            response={"command_id":command,"next_step":state["step"],"event_sequence":seq,"status":state["status"]}
            self.db.execute("INSERT INTO command VALUES(?,?,?)",(command,checksum(request),canonical(response)))
            if inject=="before-commit":
                os._exit(73)
        if inject=="after-commit":
            os._exit(74)
        return response

    def replay(self):
        view=initial_view()
        events=[]
        previous=(-1,-1)
        for expected,(seq,body,event_hash) in enumerate(self.db.execute("SELECT seq,body,hash FROM event ORDER BY seq"),1):
            event=json.loads(body)
            require(seq==expected==event["sequence"] and checksum(event)==event_hash,"JOURNAL_INTEGRITY")
            key=(event["at"],event["phase"])
            require(key>=previous,"EVENT_ORDER_INVALID")
            previous=key
            apply(view,event)
            conservation(view)
            events.append(event)
        state=self.snapshot()
        require(view==state["view"],"REPLAY_SNAPSHOT_MISMATCH")
        return state,events


def load_engine(raw,p0):
    scenario=json.loads(raw.decode("utf-8-sig"))
    frozen=load_p0(p0)
    if scenario["schema"]==ANOMALY_SCHEMA:
        slots,loader=preflight_anomalies(scenario,frozen)
        return AnomalyEngine(scenario,frozen[0],slots,frozen[2],loader)
    if scenario["schema"]==DUAL_SCHEMA:
        slots,loader=preflight_dual(scenario,frozen)
        return DualDockEngine(scenario,frozen[0],slots,frozen[2],loader)
    slots,loader=preflight(scenario,frozen)
    return FixtureEngine(scenario,frozen[0],slots,frozen[2],loader)


def time_text(at):
    return datetime.fromtimestamp(at,TZ).isoformat(timespec="seconds")


def export(output,journal,engine,elapsed):
    state,events=journal.replay()
    view=state["view"]
    current={}
    intervals=[]
    for event in events:
        d=event["data"]
        if event["kind"]=="RESOURCE_ACQUIRED":
            current[d["resource_id"]]=(d["owner"],event["at"],event["sequence"])
        if event["kind"]=="RESOURCE_RELEASED":
            owner,start,sequence=current.pop(d["resource_id"])
            require(owner==d["owner"] and start<=event["at"],"INVALID_RESOURCE_INTERVAL")
            intervals.append({"resource_id":d["resource_id"],"owner":owner,"start_at":start,"end_at":event["at"],
                              "start_sequence":sequence,"end_sequence":event["sequence"]})
    require(set(current)==set(view["leases"]),"UNBALANCED_RESOURCE_HISTORY")
    counts=Counter(p["physical"] or p["external"] for p in view["pieces"].values())
    planned_orders=defaultdict(set)
    for pid,piece in engine.pieces.items():
        planned_orders[piece["order"]].add(pid)
    departed_orders={order for order,pids in planned_orders.items()
                     if all(view["pieces"].get(pid,{}).get("physical")=="DEPARTED" for pid in pids)}
    busy=defaultdict(int)
    for row in intervals:
        if row["resource_id"] in {"FL-01","FL-02","FL-03"}:
            busy[row["resource_id"]]+=row["end_at"]-row["start_at"]
    result={"status":state["status"],"reason":state["reason"],"stage":engine.stage,
            "actual_at":time_text(state["now"]),"wall_seconds_this_process":round(elapsed,3),
            "arrival_count":len(view["pieces"]),"received_count":sum(p["external"]=="ACCEPTED" for p in view["pieces"].values()),
            "physical_and_external_states":dict(counts),"departed_whole_orders":len(departed_orders),
            "inventory_replay_matches":True,"event_count":len(events),"task_count":len(view["tasks"]),
            "event_sha256":checksum(events),"state_sha256":checksum(view),"open_resources":view["leases"],
            "device_busy_seconds":dict(busy),"b2_occupancy_seconds":sum(b["picked_at"]-b["actual_arrival_at"]
                         for b in view["b2"].values() if b["picked_at"] is not None),
            "high_rack_stored":sum(e["kind"]=="PUTAWAY_PLACED" and
                                   engine.slots[e["data"]["to_position"]]["level"]>1 for e in events),
            "high_rack_picked":sum(e["kind"]=="OUTBOUND_PICKED" and
                                   engine.slots[e["data"]["from_position"]]["level"]>1 for e in events),
            "orders":sorted(departed_orders),"vehicle":view["vehicles"]}
    # Stable event identity stays in epoch seconds; ISO fields are derived display values.
    with (output/"events.jsonl").open("w",encoding="utf-8",newline="\n") as f:
        for e in events:
            f.write(canonical({**e,"at_iso":time_text(e["at"])})+"\n")
    write_json(output/"tasks.json",view["tasks"])
    write_json(output/"resource_intervals.json",{"completed":intervals,"open":current})
    write_json(output/"b2.json",view["b2"])
    write_json(output/"state.json",view)
    write_json(output/"summary.json",result)
    return result


def drive(journal,engine,fault=None,at_step=None):
    while (state:=journal.snapshot())["status"]=="RUNNING":
        step=state["step"]
        journal.advance(engine,step,fault if step==at_step else None)


def main():
    parser=argparse.ArgumentParser(description="Isolated P1 warehouse execution")
    sub=parser.add_subparsers(dest="action",required=True)
    run=sub.add_parser("run")
    run.add_argument("--scenario",type=Path,required=True)
    run.add_argument("--p0",type=Path,required=True)
    run.add_argument("--output",type=Path,required=True)
    run.add_argument("--fault",choices=("before-commit","after-commit"))
    run.add_argument("--fault-step",type=int)
    capacity=sub.add_parser("capacity")
    for option in ("request","workbook","p0","equipment","output"):
        capacity.add_argument("--"+option,type=Path,required=True)
    for action in ("replay","resume"):
        sub.add_parser(action).add_argument("--run",type=Path,required=True)
    args=parser.parse_args()
    started=perf_counter()
    if args.action=="capacity":
        from .capacity_cli import run_capacity
        return run_capacity(args,started,Journal,write_json,source_hashes,TZ)
    if args.action=="run":
        require((args.fault is None)==(args.fault_step is None) and
                (args.fault_step is None or args.fault_step>=0),"INVALID_FAULT_INJECTION")
        p0=args.p0.resolve()
        output=args.output.resolve()
        require(not output.exists(),"RUN_OUTPUT_ALREADY_EXISTS")
        raw=args.scenario.read_bytes()
        engine=load_engine(raw,p0)
        output.mkdir(parents=True)
        scenario=output/"scenario.json"
        scenario.write_bytes(raw)
        manifest={"schema":"warehouse-execution-run-p1-v1","scope":engine.stage,"basis":"SIMULATION",
                  "p0":str(p0),"p0_hashes":P0_HASHES,"scenario_sha256":file_hash(scenario),
                  "source_sha256":source_hashes(),"python":sys.version.split()[0],
                  "shapely":shapely.__version__,"command":["python","-m","warehouse_execution",*sys.argv[1:]],
                  "created_at":datetime.now(TZ).isoformat(timespec="seconds")}
        write_json(output/"manifest.json",manifest)
        write_json(output/"route_admission.json",engine.loader)
        journal=Journal(output/"ledger.sqlite3",engine.new_state())
    else:
        output=args.run.resolve()
        manifest=read(output/"manifest.json")
        capacity_replay=args.action=="replay" and manifest["schema"]=="warehouse-capacity-run-v1"
        require((capacity_replay or manifest["schema"]=="warehouse-execution-run-p1-v1")
                and manifest["p0_hashes"]==P0_HASHES,"RUN_MANIFEST_VERSION")
        name,digest_key=("normalized_inputs.json","normalized_sha256") if capacity_replay else ("scenario.json","scenario_sha256")
        raw=(output/name).read_bytes()
        require(manifest[digest_key]==sha256(raw).hexdigest(),"SCENARIO_HASH_MISMATCH")
        if args.action=="resume":
            require(manifest["source_sha256"]==source_hashes(),"RUN_SOURCE_CHANGED")
            engine=load_engine(raw,Path(manifest["p0"]))
            require(manifest["scope"]==engine.stage,"RUN_SCOPE_MISMATCH")
        journal=Journal(output/"ledger.sqlite3",read_only=args.action=="replay")
    try:
        if args.action=="replay":
            state,events=journal.replay()
            print(canonical({"replay_matches":True,"status":state["status"],"events":len(events),
                             "event_sha256":checksum(events),"state_sha256":checksum(state["view"])}))
            return 0
        if args.action=="resume":
            journal.replay()
        drive(journal,engine,getattr(args,"fault",None),getattr(args,"fault_step",None))
        result=export(output,journal,engine,perf_counter()-started)
        print(canonical(result))
        return 0 if result["status"]=="COMPLETE" else 2
    finally:
        journal.db.close()


if __name__=="__main__":
    raise SystemExit(main())

