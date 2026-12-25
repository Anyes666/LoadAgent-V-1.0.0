"""Stage A. Replay the independent paper answers; no reading of archived cases."""
from copy import deepcopy

from experiments.linyi_joint_check.policy import Ticket
from experiments.linyi_loading_check.checker import Budget
from experiments.linyi_public_fifo.inputs import require
from experiments.linyi_public_fifo.run import write
from experiments.linyi_public_fifo.verify import check_layout
from experiments.linyi_six_recheck.policy import simulate as historical
from . import oracle
from .examples import FOUR, TRUCK, fixtures, single_boxes
from .policy import Cutoff, Policy, State
from .simulation import ledger, score, simulate

CORE = ("G0", "G1", "P", "T0", "J0")
IDENTITY = ("slot", "action", "budget", "ready", "pending", "head", "certified", "forecast",
            "sent", "exit", "dock", "layout", "stats")


def public_action(e):
    return {k: e.get(k) for k in IDENTITY}


def ticket(case, n, at):
    return Ticket(n, at, case.customers[n], *case.ledger[n])


def boundary(c):
    """Direct calls for states that cannot arise naturally after the earlier dispatches."""
    case = single_boxes([(1, 1, 1, 1000)], 1)

    def single(scan, now=FOUR, slots=1):
        r = Policy("J0", TRUCK, case.kinds, c)
        return r.decide(State((ticket(case, 1, scan),), now, slots))

    require(single(FOUR)["pending"] == 1 and single(FOUR)["action"] == "EMPTY", "registered but not ready")
    require(single(FOUR-1799)["action"] == "EMPTY" and single(FOUR-1800)["sent"] == [1], "ready boundary")
    require(single(2290, 2*86400)["exit"] == 172800+2290
            and single(2289, 2*86400)["action"] == "BLOCKED", "deadline boundary")
    require(single(0, slots=0)["action"] == "NO_BUDGET", "quota exhausted")

    two, scans = fixtures()["q6_merge"]
    live = tuple(ticket(two, i, a) for i, a in enumerate(scans, 1))
    same = State(live, FOUR, 2, waited=frozenset([1]))
    require(Policy("G1", TRUCK, two.kinds, c).decide(same)["action"] == "SEND", "second hold")
    bad = (40, 25, 15, 1000, 9999999)
    for spec in (bad, (40, 25, 16, 1000, 10**7)):
        test = single_boxes((spec, spec))
        pair = State((ticket(test, 1, 0), ticket(test, 2, 0)), FOUR, 2)
        require(Policy("G0", TRUCK, test.kinds, c).decide(pair)["sent"] == [1], "invalid stack")

    incompatible, _ = fixtures()["q6_conflict"]
    pair = State(tuple(ticket(incompatible, i, 0) for i in (1, 2)), FOUR, 2)
    uncertain = Policy("G0", TRUCK, incompatible.kinds, c, limit=Budget(0, 0, 0)).decide(pair)
    require(uncertain["meter"]["unknown"] == 1 and uncertain["sent"] == [1]
            and uncertain["rejected"] == {"real_UNRESOLVED": 1}, "timeout must not release")

    stack, _ = fixtures()["q8_stack"]
    both = State(tuple(ticket(stack, n, 0) for n in (1, 2)), FOUR, 1)
    ok = Policy("G0", TRUCK, stack.kinds, c).decide(both)
    require(len(ok["layout"]) == 2 and ok["stats"]["cross"] == 1 and ok["stats"]["floor"] == 1000,
            "cross-ticket pair")
    broken = [deepcopy(ok["layout"]) for _ in range(4)]
    broken[0].pop()
    broken[1][1][5] -= 1
    broken[2][1][:3] = broken[2][0][:3]
    broken[3][1][5] = 0
    for altered in broken:
        try:
            check_layout(stack, [1, 2], altered)
        except ValueError:
            continue
        raise ValueError("accepted damaged coordinates")

    # Optional, cache-hit and 129th query have the same charge as cache misses.
    limited = Policy("J0", TRUCK, case.kinds, c, cap=128)
    one = (ticket(case, 1, 0),)
    require(limited.decide(State(one, FOUR, 1))["sent"] == [1], "single manifest")
    for _ in range(128):
        limited._check(one, "look", True)
    require(limited.meter["extra"] == 128 and limited.meter["hits"] == 127, "extra accounting")
    try:
        limited._check(one, "look", True)
    except Cutoff:
        pass
    else:
        raise ValueError("129th query should have been rejected")
    # End-to-end action choice at a boundary that actually binds for a toy case.
    four, sc = fixtures()["q2_joint"]
    st = State(tuple(ticket(four, i, a) for i, a in enumerate(sc, 1)), FOUR, 3)
    count = Policy("J0", TRUCK, four.kinds, c).decide(st)["meter"]["extra"]
    at = Policy("J0", TRUCK, four.kinds, c, cap=count).decide(st)
    hit = Policy("J0", TRUCK, four.kinds, c, cap=count-1).decide(st)
    require(at["choice"] == hit["choice"] == "WAIT" and not at["fallback"] and at["selected"]
            and hit["fallback"] == "CAP" and not hit["selected"], "no cherry picking partial plans")
    return dict(readiness=True, deadline=True, budget=True, same_head=True, bearing_and_height=True,
                damaged_layouts_rejected=len(broken), unknown_retained=True, no_splitting=True,
                cap128=True, refused129=True, small_case_exact_cap=count)


def _verify_oracle(case, scans, clocks, ref):
    for mode in ("physical", "expanded", "restricted"):
        row = ref[mode]
        require(row["status"] in ("OPTIMAL", "INFEASIBLE") and not row["proof"]["unresolved"],
                "unresolved small oracle")
        if row["status"] == "INFEASIBLE":
            require(not row["trace"] and row["score"] is None, "infeasible with score")
            continue
        geometry = {tuple(r["orders"]): r for r in row["proof"]["manifests"]}
        sold = {}
        trips = 0
        dock = 0
        for k, step in enumerate(row["trace"]):
            group = tuple(step["sent"])
            require(k == step["slot"] and step["budget"] == case.count-trips, "oracle time or quota")
            if group:
                require(trips < case.count and not set(group).intersection(sold), "oracle repeated ticket")
                witness = geometry[group]
                require(witness["verdict"] == "PLACED", "oracle missing certificate")
                check_layout(case, group, witness["layout"])
                dock = max(dock, k*clocks["step"]+1845) + 415 + 30*sum(case.ledger[i][0] for i in group)
                require(dock == step["exit"], "oracle exit")
                for i in group:
                    require(scans[i-1]+1800 <= k*14400 and dock <= scans[i-1]+172800, "oracle time")
                    sold[i] = dock-scans[i-1]
                trips += 1
        require(set(sold) == set(case.ledger) and [trips, sum(sold.values()), max(sold.values(), default=0)]
                == row["score"] and trips >= row["lower_bound"], "oracle reconstruction")

def check_answers(scores, events, refs):
    """Answers use frozen call-time arithmetic, not optimization output as the expected values."""
    def trips(key):
        return [None if scores[key][a] is None else scores[key][a][0] for a in CORE]

    def path(key, arm):
        return [r["sent"] for r in events[key][arm] if r["sent"]]

    def diff(key, arm, relative="G0"):
        return scores[key][arm][1]-scores[key][relative][1]

    require(trips("q1_loading") == [3, 3, 2, 3, 2]
            and path("q1_loading", "P") == [[1, 3], [2, 4]]
            and diff("q1_loading", "J0") == -14340, "Q1")
    require(trips("q1_quota") == [None, None, 2, None, 2], "Q1 insufficient vehicle quota")
    require(trips("q2_joint") == [3, 3, 3, 3, 2] and path("q2_joint", "J0") == [[1, 3], [2, 4]]
            and diff("q2_joint", "G1") == 43200 and diff("q2_joint", "J0") == 28860, "Q2")
    require(events["q2_joint"]["J0"][1]["action"] == "WAIT"
            and events["q2_joint"]["T0"][1]["action"] == "SEND", "Q2 timing")
    for a in CORE:
        for i in (0, 1):
            def visible(row):
                return {k: v if k != "meter" else {x: y for x, y in v.items() if x != "geometry_ns"}
                        for k, v in row.items() if k != "ns"}
            require(visible(events["q3_thin"][a][i]) == visible(events["q3_wide"][a][i]),
                    "Q3 different actions on same history")
    require(refs["q3_thin"]["restricted"]["trace"][1]["action"] == "WAIT"
            and refs["q3_wide"]["restricted"]["trace"][1]["action"] == "SEND"
            and diff("q3_wide", "J0") == 28800 and trips("q3_thin") == [2, 1, 2, 1, 1], "Q3")
    require(trips("q4_quota") == [None, 2, None, 2, 2]
            and trips("q4_free") == [3, 2, 3, 2, 2], "Q4")
    require(events["q5_unlock"]["G1"][1]["forecast"] == [1, 2, 3]
            and path("q5_unlock", "G1") == [[1, 3, 4, 5], [2]], "Q5")
    require(trips("q6_merge") == [2, 1, 2, 1, 1] and trips("q6_conflict") == [2]*5, "Q6")
    require(trips("q7_wave") == [2, 1, 2, 1, 1], "Q7 quiet")
    for arm in ("T1", "J1"):
        event = events["q7_wave"][arm][2]
        require(event["choice"] == "S0" and event["worlds"] == 2 and len(event["selected"]) == 2
                and not event["drop_wave"] and scores["q7_wave"][arm][:2] == [2, 2*17590], "Q7 stress")
        rows = {(p["first"], p["world"]): p for p in event["paths"] if not p["left"]}
        for first in ("S0", "WAIT"):
            # At 08:00 the ages of A, B and virtual B' are 15300, 900, -13500.
            require(rows[first, 1]["exit_sum_from_call"]+2700 == 3*22410, "Q7 pressure arithmetic")
        require(rows["S0", 0]["exit_sum_from_call"]+16200 == 2*17590
                and rows["WAIT", 0]["exit_sum_from_call"]+16200 == 2*24820, "Q7 base arithmetic")
    require(trips("q8_stack") == [1]*5 and trips("q8_height") == [None]*5
            and trips("q8_empty") == [0]*5, "Q8")
    for key, expected in (("extra_third", [2, 2, 3]), ("extra_idle", [1, 2, 2])):
        require([refs[key][m]["score"][0] for m in ("physical", "expanded", "restricted")] == expected,
                "action-set bound "+key)


def execute(out, c, log):
    from .review import validate
    rows, answers, references = {}, {}, {}
    checks = boundary(c)
    for name, (case, scans) in fixtures().items():
        ans, data, traces = {}, {}, {}
        ref = oracle.solve(case, scans, 1, c)
        _verify_oracle(case, scans, c, ref)
        for arm in CORE+(("T1", "J1") if name == "q7_wave" else ()):
            queries = []

            def record(kind, value):
                if kind == "candidate":
                    queries.append(value)

            events = simulate(case, scans, 1, c, arm, record)
            stats = ledger(case, scans, 1, c, events)
            if arm in CORE:
                checked = validate(case, scans, 1, c, arm, events, queries, Budget())
                require(stats["waits"] == checked["waits"] and stats["trips"] == checked["trips"], "service")
            if arm in ("G0", "G1"):
                baseline, _ = historical(arm, case, scans, 1, c, Budget(), lambda *_: None)
                require(list(map(public_action, events)) == list(map(public_action, baseline)), "historical rule")
            cost = score(stats)
            if cost is not None:
                require(ref["restricted"]["status"] == "OPTIMAL" and cost >= ref["restricted"]["score"],
                        "online better than the same-rule oracle")
            ans[arm] = cost
            data[arm] = events
            traces[arm] = dict(stats=stats, events=events, queries=queries, score=cost)
        rows[name] = data
        answers[name] = ans
        references[name] = ref
        write(out/(name+".json"), dict(vehicle=case.vehicle, quota=case.count, kinds=case.kinds,
              orders=case.customers, synthetic_scans=scans, ledger=case.ledger, oracle=ref, online=traces))
        log("Small example "+name+" | "+str(len(ans))+" rules with 3 offline comparisons")
    check_answers(answers, rows, references)
    compact = {name: {k: {field: v[field] for field in ("status","score","lower_bound")}
                       for k, v in result.items()} for name, result in references.items()}
    summary = dict(passed_questions=8, artificial_only=True, inputs=len(rows), controls=compact,
                   scores=answers, online_runs=sum(map(len, answers.values())), boundary=checks)
    write(out/"summary.json", summary)
    return summary
