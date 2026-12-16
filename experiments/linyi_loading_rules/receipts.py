"""Release pins and files for local reproduction."""
from .inputs import REPRO,REPRO_SHA
from .source import FREEZE,PIN as F_HASH
from .cohorts import CENSUS,CENSUS_SHA
from .review import BATCH,SHA
from .procure import PLAN,PIN as P_HASH
from .limits import PREV,PIN as N_HASH
from .clarify import LIMITS,PIN as B_HASH
from .delay import FOLLOW,KEY,DEPS
from .archive import read,ROOT,OUT,parent,check,digest

DELAY="RUN_20261216_025850_delay"
DELAY_SHA="2277aeb976ea1e8b50f3f2f8bf911dd53c968038ebb801f1a39fde09b5c6b93e"
PINS={REPRO:REPRO_SHA,FREEZE:F_HASH,CENSUS:CENSUS_SHA,BATCH:SHA,PLAN:P_HASH,PREV:N_HASH,
      LIMITS:B_HASH,FOLLOW:KEY,DELAY:DELAY_SHA}
RECEIPTS=dict(reproduced=REPRO,lock=FREEZE,census=CENSUS,anchors=CENSUS,books=BATCH,layouts=PLAN,
              purchase=PREV,bounds=LIMITS,follow=FOLLOW,common=DELAY,delay=DELAY)
PRIVATE=dict(tickets=CENSUS,paired=BATCH,visits=PREV,windows=LIMITS,follow_rows=FOLLOW)


def book(r):
    for tag,sha in PINS.items():
        r.seal(tag,sha)
        m=parent(tag)[2]
        for name,h in m["source_hashes"].items():
            if name.startswith("experiments/linyi_loading_rules/"):
                check(h==digest(ROOT/name),"source differs from pinned calculation "+name)
    return {k:read(r.get(v,k+".json")) for k,v in RECEIPTS.items()}
