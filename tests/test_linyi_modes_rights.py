"""Very small enumerations are synthetic tests of counts. No real trajectories are modified."""
from collections import Counter
from itertools import product
import pytest
from experiments.linyi_modes.rights import rank


def vehicles(counts):
    return [dict(pool=0,cut=4*3600*(1+j),bus=i,ids=[i],net=100) for i,j in enumerate(
              j for j,n in enumerate(counts) for _ in range(n))]

@pytest.mark.parametrize("counts",[(4,2,2),(4,3,4),(1,2,2),(0,0,0),(2,2,3),(3,0,2),(1,2,1)])
def test_combined_quota_with_refusal_not_using_daily_right(counts):
    v=vehicles(counts)
    result,files=rank(v,[dict(quota=1)])
    best=0
    for mask in product((0,1),repeat=len(v)):
        if sum(mask)>4:
            continue
        counts_in=Counter(x["cut"] for x,yes in zip(v,mask) if yes)
        if max(counts_in.values(),default=0)<=2:
            best=max(sum(mask),best)
    assert result["combinedShort"]==len(v)-best
    assert len(files["blocked"])==result["combinedShort"]
    assert result["combinedShort"]<=result["noReuseShort"]
    if counts==(4,2,2):
        assert (result["slotShort"],result["dailyShort"],result["overlapRanks"])==(2,4,0)
        assert result["combinedShort"]==4 and result["noReuseShort"]==6

def test_midnight_and_pool_changes_reset_the_correct_counter():
    vs=vehicles([2,2,2])
    vs[4].update(cut=86400)
    vs[5].update(pool=1)
    counts,trace=rank(vs,[dict(quota=1),dict(quota=1)])
    assert not trace["blocked"] and counts["dayEnvelope"]==5 and counts["slotEnvelope"]==3
