"""Paired comparisons of complete simulated runs. Positive = savings by the second method."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from fractions import Fraction
from itertools import combinations
from statistics import mean
from typing import NamedTuple

from experiments.linyi_public_fifo.inputs import require

ARMS = ("V0","F0","G0","V1","F1","G1")
LEVELS = ("VF","FG","VG")
SCOPES = ("all","A","B","both")


class Dispatch(NamedTuple):
    slot: int
    exit: int
    boxes: int


@dataclass
class Observation:
    stats: dict
    events: list
    sent: dict
    seconds: int
    worst: int
    unknown: int

    @property
    def full(self):
        return self.stats["full"]

    @property
    def trips(self):
        return self.stats["trips"]


def observe(events, stats, scans, clock, unknown=0):
    """Use original clocks only in memory. Do not publish registration timestamps."""
    sent = {}
    for e in events:
        if e["sent"]:
            dock = clock["step"]*e["slot"]+clock["response"]+clock["gate"]
            require(e["dock"] == dock and e["exit"] == dock+clock["work"]+clock["each"]*len(e["layout"]),
                    "nonzero dock queue or time drift")
            for i in e["sent"]:
                require(i not in sent and scans[i-1]+clock["ready"] <= clock["step"]*e["slot"] and
                        e["exit"] <= scans[i-1]+clock["due"], "release gate")
                sent[i] = Dispatch(e["slot"],e["exit"],len(e["layout"]))
    waits = [v.exit-scans[i-1] for i,v in sent.items()]
    require(stats["ontime"] == len(sent) and stats["full"] == (len(sent)==len(scans)) and not stats["late"]
            and stats["unsent"] == sorted(set(range(1,len(scans)+1))-sent.keys()), "observation coverage")
    require(stats["trips"] == sum(bool(e["sent"]) for e in events), "departure count")
    return Observation(stats,events,sent,sum(waits),max(waits,default=0),unknown)


def split(keys):
    by = set(keys)
    return dict(all=list(keys), A=[k for k in keys if k.endswith("A")], B=[k for k in keys if k.endswith("B")],
                both=[k for k in keys if k[:-1]+"A" in by and k[:-1]+"B" in by])


def common(table, keys, arms):
    return [k for k in keys if all(table[k,a].full for a in arms)]


def signs(values):
    n = Counter((x>0)-(x<0) for x in values)
    return [n[1],n[0],n[-1]]


def distribution(keys, values):
    """An additional robustness check drops one entire public file at a time."""
    groups = defaultdict(list)
    for k,v in zip(keys,values,strict=True):
        groups[k[:-1]].append(v)
    files = {name:Fraction(sum(x),len(x)) for name,x in groups.items()}
    total = sum(values)
    positive,tied,negative = signs(values)
    wp,we,wn = signs(files.values())
    reduced = [total-sum(g) for g in groups.values()] if len(groups)>1 else []
    value = mean(files.values()) if files else None
    return dict(total=total if keys else None, wins_ties_losses=[positive,tied,negative], files=len(files),
                file_mean=round(float(value),6) if files else None, file_wins_ties_losses=[wp,we,wn],
                raw_direction=(total>0 and positive>negative) if keys else None,
                strong_direction=(total>0 and positive>negative and value>0 and wp>wn) if keys else None,
                leave_file_out_range=[min(reduced),max(reduced)] if reduced else None)


def transitions(left, right):
    return sorted(left.sent.keys()-right.sent.keys()),sorted(right.sent.keys()-left.sent.keys())


def service(table, keys, a, b):
    lost,restored,missed,recovered = [],[],[],[]
    for k in keys:
        x,y = table[k,a], table[k,b]
        if x.full and not y.full:
            lost.append(k)
        if y.full and not x.full:
            restored.append(k)
        left,right = transitions(x,y)
        missed.extend([k,i] for i in left)
        recovered.extend([k,i] for i in right)
    return dict(n=len(keys),lost=lost,restored=restored,added_unsent=missed,recovered=recovered)


def hms(seconds):
    if seconds is None:
        return None
    n = round(abs(seconds))
    return ("-" if seconds<0 and n else "")+f"{n//3600:02}:{n//60%60:02}:{n%60:02}"


def summary(table, keys, a):
    rows = [table[k,a] for k in keys]
    if not rows:
        return dict(n=0)
    require(all(t.full for t in rows), "incomplete run in cost panel")
    n = sum(len(t.sent) for t in rows)
    many = len(rows)>1
    return dict(n=len(keys),files=len({k[:-1] for k in keys}),tickets=n,trips=sum(t.trips for t in rows),
                mean=hms(Fraction(sum(t.seconds for t in rows),n)) if many else None,
                worst=hms(max(t.worst for t in rows)) if many else None,
                holds=sum(t.stats["holds"] for t in rows),kept=sum(t.stats["forecast_kept"] for t in rows),
                missed_target=sum(t.stats["holds"]-t.stats["new_boarded"] for t in rows),
                bypasses=sum(t.stats["bypasses"] for t in rows),returns=sum(t.stats["returns"] for t in rows),
                unresolved=sum(t.unknown for t in rows))


def comparison(table, keys, a, b, clock):
    if not keys:
        return dict(n=0)
    trips,seconds,worst = [],[],[]
    shifts,handling,exits = [],[],[]
    split_count = Counter()
    for k in keys:
        x,y = table[k,a],table[k,b]
        require(x.full and y.full and x.sent.keys()==y.sent.keys(), "unpaired outcomes")
        dt,dw = x.trips-y.trips,x.seconds-y.seconds
        trips.append(dt)
        seconds.append(dw)
        worst.append(x.worst-y.worst)
        split_count[(dt>0)-(dt<0),(dw>0)-(dw<0)] += 1
        subtotal = 0
        for i,j in x.sent.items():
            v = y.sent[i]
            shift = j.slot-v.slot
            part = (j.boxes-v.boxes)*clock["each"]
            saved = j.exit-v.exit
            require(saved == shift*clock["step"]+part, "departure time components")
            shifts.append(shift)
            handling.append(part)
            exits.append(saved)
            subtotal += saved
        require(subtotal == dw, "paired waiting sum")
    n = len(exits)
    lowest = max(table[k,a].worst for k in keys)
    highest = max(table[k,b].worst for k in keys)
    return dict(n=len(keys),tickets=n,trips=distribution(keys,trips),waiting=distribution(keys,seconds),
                per_ticket=hms(Fraction(sum(seconds),n)),mean_saved_s=round(sum(seconds)/n,6),
                extra_ticket_hours_per_trip=round(-sum(seconds)/3600/sum(trips),6) if sum(trips)>0 else None,
                worst_changes=signs(worst),worst_change_s=highest-lowest,
                no_delay_cost=sum(seconds)>=0 and highest<=lowest,
                worse_worst=[k for k,s in zip(keys,worst) if s<0],
                earlier_equal_later=signs(exits),earlier_same_later_slot=signs(shifts),
                later_4h=sum(s<=-14400 for s in exits),max_postponement_s=max(0,-min(exits)),
                slot_saved_s=sum(shifts)*clock["step"],handling_saved_s=sum(handling),
                trip_wait_grid=[[split_count[x,y] for y in (1,0,-1)] for x in (1,0,-1)],
                fewer=[k for k,t in zip(keys,trips) if t>0],more=[k for k,t in zip(keys,trips) if t<0])


def interaction(table, keys, code):
    x,y = code
    def values(field):
        def gain(k,s):
            return getattr(table[k,x+s],field)-getattr(table[k,y+s],field)
        return [gain(k,"1")-gain(k,"0") for k in keys]
    require(common(table, keys, [x+"0",x+"1",y+"0",y+"1"])==list(keys), "interaction panel")
    trips,seconds = values("trips"),values("seconds")
    n = sum(len(table[k,x+"0"].sent) for k in keys)
    return dict(n=len(keys),tickets=n,trips=distribution(keys,trips),waiting=distribution(keys,seconds),
                per_ticket=hms(Fraction(sum(seconds),n)) if n else None,
                positive=[k for k,v in zip(keys,trips) if v>0],negative=[k for k,v in zip(keys,trips) if v<0])


def panel(table, keys, arms, clock):
    out = {}
    for scope,ks in split(keys).items():
        available = [c for c in LEVELS if all(l+s in arms for l in c for s in "01")]
        pieces = {c:interaction(table,ks,c) for c in available}
        if len(pieces)==3 and ks:
            for field in ("trips","waiting"):
                require(pieces["VF"][field]["total"]+pieces["FG"][field]["total"] ==
                        pieces["VG"][field]["total"], "joint decomposition")
        out[scope] = dict(keys=ks,arms={a:summary(table,ks,a) for a in arms}, interaction=pieces,
                          pairs={a+"_"+b:comparison(table,ks,a,b,clock) for a,b in combinations(arms,2)})
    return out


def first_action(left, right):
    """Same initial state and same irrevocable actions imply the same waiting queue and capacity."""
    for x,y in zip(left.events,right.events,strict=True):
        require((x["slot"],x["head"],x["ready"],x["pending"],x["budget"]) ==
                (y["slot"],y["head"],y["ready"],y["pending"],y["budget"]), "prefix state drift")
        if (x["action"],x["sent"]) != (y["action"],y["sent"]):
            return x,y
        if x["sent"]:
            require(x["exit"] == y["exit"], "changed handling on same load")
    require(left.seconds == right.seconds and left.trips == right.trips and left.sent == right.sent,
            "same actions but different outcome")
    return None


def witnesses(table, keys, level):
    saved = []
    for k in common(table,keys,[level+"0",level+"1"]):
        left,right = table[k,level+"0"],table[k,level+"1"]
        hit = first_action(left,right)
        if hit:
            x,y = hit
            require(x["action"] == "SEND" and y["action"] == "WAIT"
                    and x["sent"] == x["certified"] == y["certified"] and x["sent"], "timing contrast")
            if left.trips != right.trips:
                saved.append([k,x["slot"],left.trips-right.trips])
    return saved


def gates(table, keys, pre, clock):
    pairs = {}
    for a,b in combinations(ARMS,2):
        subsets = split(common(table,keys,[a,b]))
        pairs[a+"_"+b] = dict(service80=service(table,keys,a,b),service43=service(table,pre,a,b),
                              own={nm:comparison(table,sub,a,b,clock) for nm,sub in subsets.items()})
    all_six = panel(table,common(table,keys,ARMS),ARMS,clock)
    four = {}
    for code in LEVELS:
        arms = [a for a in ARMS if a[0] in code]
        four[code] = panel(table,common(table,keys,arms),arms,clock)
    waiting = panel(table,common(table,keys,ARMS[3:]),ARMS[3:],clock)
    for k in all_six["all"]["keys"]:
        for field in ("trips","seconds"):
            gains = {}
            for code in LEVELS:
                x,y = code
                gains[code] = sum(sign*(getattr(table[k,x+s],field)-getattr(table[k,y+s],field))
                                  for s,sign in (("1",1),("0",-1)))
            require(gains["VG"] == gains["VF"] + gains["FG"], "per-key decomposition")
    proofs = {l:witnesses(table,keys,l) for l in "VFG"}
    vg = four["VG"]
    old_scope = ("A","B","both")
    ref = ["V0_G1","V1_G1","G0_G1"]
    old = dict(witness=any(k in vg["all"]["keys"] for l in "VG" for k,_,_ in proofs[l]),
               no_new_failure=all(not pairs[q]["service80"]["lost"] for q in ref),
               no_new_unsent=all(not pairs[q]["service43"]["added_unsent"] for q in ref),
               fewer_trips_each=all(vg[z]["pairs"][q].get("trips",{}).get("raw_direction")
                                    for z in old_scope for q in ref),
               positive_interaction=all(vg[z]["interaction"]["VG"]["trips"]["raw_direction"] for z in ("A","B")),
               robust_wait=all(vg[z]["pairs"][q].get("no_delay_cost") for z in old_scope for q in ref))
    checks = {}
    for q,data in pairs.items():
        checks[q] = dict(service_ok=not data["service80"]["lost"] and not data["service43"]["added_unsent"],
                         stable_fewer=all(all_six[s]["pairs"][q].get("trips",{}).get("strong_direction")
                                          for s in SCOPES),
                         stable_shorter=all(all_six[s]["pairs"][q].get("waiting",{}).get("strong_direction")
                                            for s in SCOPES),
                         no_wait_cost=all(all_six[s]["pairs"][q].get("no_delay_cost") for s in SCOPES))
    service_gate = all(checks[a+"_G1"]["service_ok"] for a in ARMS[:-1])
    joint = {code:{f:all(all_six[z]["interaction"][code][f]["strong_direction"] for z in SCOPES)
                   for f in ("trips","waiting")} for code in LEVELS}
    return dict(pairs=pairs,common=all_six,four=four,waiting=waiting,witnesses=proofs,
                historical_gates=old,checks=checks,service_gate=service_gate,interaction_gates=joint,
                stable_joint_gain=service_gate and all(old.values()))
