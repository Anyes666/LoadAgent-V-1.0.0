"""Integer-fen identities shared by the economic diagnostics."""
from collections import Counter

DAY = 86_400
DUE = DAY * 2
TARGET = 300_000
VOLUME = 3_200_000_000
COSTS = ("packing", "transfer", "price", "preWait", "readyWait", "postWait", "topup", "salary")
TIMES = ("preWait", "readyWait", "postWait")
PREP = ("REJOIN", "REPACK", "BUILD", "BIND", "PUTAWAY")


def need(test, message):
    if not test:
        raise ValueError(message)


def wait(seconds, rate=200):
    need(type(seconds) is int and seconds >= 0 and type(rate) is int and rate >= 0, "time or hourly fee")
    return (seconds * rate + 3599) // 3600


def buy(volume, grams, rate):
    """Ticket-level positive round-half-up. 3.2 m³ per tonne."""
    need(all(type(n) is int and n > 0 for n in (volume, grams, *rate)) and len(rate) == 2, "price inputs")
    n = max(volume, 3200 * grams) * rate[0]
    d = VOLUME * rate[1]
    return (2 * n + d) // (2 * d)


def totals(rows, keys):
    c = Counter()
    for r in rows:
        for k in keys:
            c[k] += r[k]
    return {k: c[k] for k in keys}


def split2(aa, ba, ab, bb):
    """Average the two possible orders of replacement. Values in half fen."""
    first = ba - aa + bb - ab
    second = ab - aa + bb - ba
    need(first + second == 2 * (bb - aa), "attribution")
    return first, second


def stage(p, t):
    """Counterfactual scope label, never a grant of approval."""
    if p["channel"] in ("ISO", "EXPERT"):
        need(not t["eligible"], "special freight")
        return p["channel"]
    need(p["channel"] == "STANDARD" and p["solo"] and p["kind"] != "FORM"
         and t["eligible"] == (not p["requiresDeclaration"]), "scope definition")
    if t["eligible"]:
        return "STRICT"
    return {"PHYSICAL_EVIDENCE_REQUIRED": "PHYSICAL", "IDENTITY_REQUIRED": "IDENTITY",
            "CONTENTS_AND_PACKAGING_REQUIRED": "STANDARD"}[p["reason"]]


def fleet_rows(spec, vehicles):
    trucks = sorted((t for t in vehicles["templates"] if t["source"] == "CONTRACT"),
                    key=lambda t: t["mm"][0])
    need([t["mm"][0] for t in trucks] == spec["lengths"] and len(trucks) == 5 and
         all(t["response_s"] == 1800 and t["cost_fen"] > 0 for t in trucks), "vehicle scope")
    return trucks


def check_scope(spec, model, ps, rate):
    need(spec["scope"] == "DEV" and spec["seed"] == 20261215 and spec["rate"] == rate and
         spec["orders30"] == len(model["stream"]) == 41334 and
         spec["templates"] == len(ps) == len(model["templates"]) == 1399 and
         len({p["id"] for p in ps}) == len(ps) and len(model["bulk"]) == 197 and
         [spec[x] for x in ("paidFenS","gate","dock","response","target","deadline",
          "ticketFenHour","vehicleFenHour","fixed","callOffset","shiftsS","positions")] ==
         [1, 45, 415, 1800, TARGET, DUE, 200, 6000, 90, 100800, 28800, 29] and
         spec["waiting"] == [12000, 6000, 0] and tuple(spec["extraRoles"]) == PREP, "study scope")
    rules = model["rules"]
    need([rules[x] for x in ("window","delay","gate","dock","deadline","target")] ==
         [14400,7200,45,415,DUE,TARGET], "prior rules")
    need(sum(model["resources"]["pools"][k] for k in rules["roles"]) == spec["positions"], "staffing")
    for i, (p, t) in enumerate(zip(ps, model["templates"])):
        need(t["net"] == p["netFreightFen"] > 0 and t["stop"] == p["stop"] and
             (stage(p, t) == "STRICT") == (str(i) in model["bulk"]), "profile identity")
