"""Select by filename only, pin the underlying study, keep private clock values in RAM."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
from zipfile import ZipFile

from experiments.linyi_early_dispatch import run as early
from experiments.linyi_public_fifo.inputs import ROOT, digest, parse, read, require
from experiments.linyi_rolling_v1 import run as rolling

HERE = Path(__file__).resolve().parent
DESIGN = "efb6f14436bd6bbc0189850a6ab4522743a6ecad76fecd723a2c1ac30a6b7e05"
PROTOCOL = "39d3d79de7f9b04994d69c9172ae122758a927425c4c3b650b95c4093e9e21a7"


def pin():
    require(digest(HERE/"design.json") == DESIGN and digest(HERE/"protocol.md") == PROTOCOL, "design drift")
    cfg = read(HERE/"design.json")
    for name, expected in (("archive", "archive_sha256"), ("base_run", "base_sha256"),
                           ("base_seal", "base_seal_sha256"), ("design_parent", "parent_sha256")):
        require(digest(ROOT/cfg[name]) == cfg[expected], "changed prior " + name)
    seal = ROOT/cfg["base_seal"]
    report = read(seal)
    require(all(digest(seal.parent/f) == h for f,h in report["files"].items()), "prior acceptance")
    old, base = early.pin()
    prior = early.check_batch((ROOT/cfg["base_run"]).parent, "paired", early.sources())
    require(cfg["cap"] == old["cap"] == base["additional_checks_per_tick"]
            and prior["parameters"]["clock"] == base["clock"], "policy or time drift")
    return cfg, base


def _hash(data):
    return sha256(json.dumps(data, separators=(",", ":"), sort_keys=True).encode()).hexdigest()


def fingerprints(case):
    """Content, ignoring rotations and renumbering. Also flag cargo reused with different grouping."""
    tickets = []
    for i in sorted(case.customers):
        ticket = []
        for k, count in case.customers[i].items():
            b = case.kinds[k]
            item = (*sorted(b[:2]), *b[2:])
            ticket.extend([item]*count)
        tickets.append(sorted(ticket))
    return dict(ordered=_hash(tickets), unordered=_hash(sorted(tickets)),
                cargo=_hash(sorted(box for t in tickets for box in t)))


def choose(names, spec):
    ordered = sorted(names, key=lambda s:int(s.split("_", 1)[0]))
    size = spec["block_size"]
    require(len(ordered) == len(set(ordered)) == 2*spec["per_stratum"], "archive scope")
    def rank(name):
        return sha256((spec["salt"]+"/"+name).encode()).hexdigest()
    chosen = set()
    for n, i in enumerate(range(0, len(ordered), size)):
        limit = spec["odd_block" if n % 2 else "even_block"]
        chosen.update(sorted(ordered[i:i+size], key=rank)[:limit])
    require(len(chosen) == spec["per_stratum"], "split size")
    return [(name, name in chosen) for name in ordered]


def inventory(cfg, original):
    """No loading checks or policy execution here. Reserved entries are never unpacked."""
    all_files, accepted, used, overlaps = [], {}, {}, {}
    old = {int(k[:-1]):v[0] for k,v in original.items()}
    with ZipFile(ROOT/cfg["archive"]) as z:
        for level in (cfg["dev"], *cfg["transfer"]):
            accepted[level] = {}
            names = [n for n in z.namelist() if re.fullmatch(r"\d+_n060_m400_bt"+str(level)+r"\.txt", n)]
            for name, selected in choose(names, cfg["split"]):
                number = int(name.split("_")[0])
                dev = level == cfg["dev"]
                row = dict(name=name, number=number, types=level, status="RESERVED")
                all_files.append(row)
                if not dev and not selected:
                    continue
                data = z.read(name)
                row["sha256"] = sha256(data).hexdigest()
                try:
                    case = parse(data, name, dict(cfg, types=level))
                except (KeyError, TypeError, ValueError, IndexError, ArithmeticError) as error:
                    row.update(status="INVALID", failure=type(error).__name__, reason=str(error)[:100])
                    require(not dev, "cannot parse old source")
                    continue
                hashes = fingerprints(case)
                row.update(hashes, quota=case.count)
                if dev:
                    require(case == old[number], "old cargo drift")
                duplicate = used.get(hashes["unordered"])
                if duplicate is not None:
                    row["duplicate_of"] = duplicate
                    if not dev:
                        row["status"] = "DUPLICATE"
                        continue
                if hashes["cargo"] in overlaps:
                    row["shared_box_pool"] = overlaps[hashes["cargo"]]
                overlaps.setdefault(hashes["cargo"], number)
                used.setdefault(hashes["unordered"], number)
                row["status"] = "DEV" if dev else "TRANSFER"
                accepted[level][number] = case
        require(set(accepted[cfg["dev"]]) == set(old) and len(all_files) == 120
                and len({v["number"] for v in all_files}) == len(all_files), "incomplete source audit")
    return all_files, accepted


def load(cfg, base):
    book = {}
    dev, _, _, _, budget = rolling.input_panel(base, book)
    require(book == read(ROOT/cfg["base_run"])["data_hash"]["frozen"], "changed underlying clocks")
    catalog, boxes = inventory(cfg, dev)
    clocks = {profile: dev["381"+profile][1:] for profile in cfg["profiles"]}
    require(all(v[1:] == clocks[k[-1]] for k,v in dev.items()), "clock mismatch")
    panels = {n: {str(number)+profile:(case, *clocks[profile])
                  for number,case in rows.items() for profile in cfg["profiles"]}
              for n,rows in boxes.items()}
    require(panels[cfg["dev"]] == dev, "legacy input round trip")
    counts = Counter(r["status"] for r in catalog)
    identity = dict(archived_clocks=book, archive=cfg["archive_sha256"], content_hash=_hash(catalog),
                    prior_experiment=cfg["base_sha256"], prior_report=cfg["base_seal_sha256"],
                    selected={r["name"]:r["sha256"] for r in catalog if "sha256" in r}, counts=dict(counts))
    return panels, catalog, identity, budget
