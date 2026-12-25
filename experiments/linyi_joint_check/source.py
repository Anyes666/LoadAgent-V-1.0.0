"""Re-use the pinned public parser and the two previously verified enterprise clocks."""
from collections import Counter
from csv import DictReader
from hashlib import sha256
from math import prod
from pathlib import Path
from zipfile import ZipFile

from experiments.linyi_public_fifo.inputs import ROOT, HERE as FIRST, digest, load, parse, read, require

HERE = Path(__file__).resolve().parent
DESIGN = "a27e4333af1da2b8187b0af32f6316e292bd8430e2f400da13b657cdd43cd544"
PROTOCOL = "4e9d1b43f6179664865cadde7a1f035c449cf59420938491814eaa8263c71f15"


def bound(case, scans, c):
    """Offline necessary conditions only. No result here enters a policy."""
    t = case.vehicle
    total = Counter()
    def area(q):
        val = 0
        for k, n in q.items():
            l, w, h, m, _, b = case.kinds[k]
            can = h*2 <= t.height and m*100000 <= l*w*b
            val += l*w*((n+1)//2 if can else n)
        return val
    over = []
    for i, q in sorted(case.customers.items()):
        total.update(q)
        if area(q) > t.width*t.length:
            over.append(i)
    step = c["step"]
    first = (min(scans)+c["ready"]+step-1)//step
    last = (max(scans)+c["due"]-c["response"]-c["gate"]-c["work"]-c["each"])//step
    slots = last-first+1
    ceil = lambda n, cap: (n+cap-1)//cap
    mass = sum(x[1] for x in case.ledger.values())
    cube = sum(x[2] for x in case.ledger.values())
    floor = area(total)
    lower = max(ceil(floor, t.length*t.width), ceil(mass, t.payload100), ceil(cube, prod(t[:3])))
    reasons = []
    if over:
        reasons.append("整票")
    if lower > case.count:
        reasons.append("车额")
    if lower > slots:
        reasons.append("时点")
    return dict(hard=bool(reasons), reasons="+".join(reasons) or "待摆放与排时", over=over,
                area=floor, lower=lower, slots=slots, K=case.count)


def prepare(cfg, sources):
    def pin(name, path, expected):
        require(digest(path) == expected, "source drift: "+name)
        sources[name] = dict(reference=path.relative_to(ROOT.parent).as_posix(), sha256=expected)

    require(digest(HERE/"protocol.md") == PROTOCOL and digest(HERE/"design.json") == DESIGN, "frozen design")
    prior = ROOT/cfg["base"]/"manifest.json"
    pin("fifo_manifest", prior, cfg["base_hash"])
    pin("fifo_acceptance", ROOT/cfg["first_review"], cfg["first_review_hash"])
    old = read(prior)
    require(old["stage1_met"] and old["status"] == "SUCCESS", "stage one")
    for p, sha in old["source_hashes"].items():
        require(digest(ROOT/p) == digest(prior.parent/"source"/p) == sha, "same first-stage source")
    params = read(FIRST/"design.json")
    require(params == old["parameters"] and all(cfg[k] == params[k] for k in ("clock", "rules", "pack")),
            "common clock and acceptance")
    _, clocks = load(params, sources)
    folder = ROOT/params["previous"]
    public_table = folder/cfg["initial_screen"]
    pin("static_table", public_table, cfg["screen_sha256"])
    with public_table.open(encoding="utf-8-sig", newline="") as f:
        table = {int(row["编号"]): row for row in DictReader(f)}
    cases, status = {}, {}
    with ZipFile(folder/"公开来源/Overview.zip") as z:
        names = sorted(n for n in z.namelist() if n.endswith(cfg["archive_filter"]))
        require(len(names) == len(table) == cfg["n_files"] == 40, "full specification group")
        for name in names:
            i = int(name[:3])
            raw = z.read(name)
            row = table[i]
            require(i not in cases and row["文件"] == name, "case selection")
            sources["entry_"+str(i)] = dict(archive="public_archive", entry=name, sha256=sha256(raw).hexdigest())
            case = cases[i] = parse(raw, name, params["public"])
            for template, scans in clocks.items():
                screen = bound(case, scans, cfg["clock"])
                status[str(i)+template] = screen
                require((screen["area"], screen["lower"], screen["K"], len(screen["over"]), screen["reasons"]) ==
                        (int(row["跨票面积"]), int(row["跨票趟数下界"]), int(row["K"]),
                         int(row["跨票单票超限数"]), row["跨票"+template]), "prior area check")
    require(len(status) == 80 and sum(s["hard"] for s in status.values()) == 37, "full screen")
    return cases, clocks, status
