"""Independent all-second and expanded-copy checks of the cross-day diagnostic."""
from collections import Counter
from fractions import Fraction
import random
from experiments.linyi_calibration import rolling,ceiling


def test_closed_end_and_grouped_ties():
    source=[(12,1,0),(12,1,0),(15,1,1),(15,4,1),(16,1,1)]
    times=list(rolling.sweep(list(reversed(source)),3))
    assert [t for t,_ in times]==[12,15,16]
    assert times[1][1]==({1:1,4:1},{1:2,4:1},{1:3,4:1})
    assert times[2][1]==({1:1,4:1},{1:1,4:1},{1:2,4:1})
    assert times[0][1][2]=={1:2}


def test_matches_naive_counts_by_timestamp():
    rng=random.Random(410)
    src=[(rng.randrange(70),rng.randrange(9),rng.randrange(4)) for _ in range(100)]
    for t,counts in rolling.sweep(src,17):
        current=[(j,d) for tm,j,d in src if t-17<=tm<=t]
        assert counts==({j:1 for j,d in current},Counter(j for j,d in set(current)),
                         Counter(j for j,d in current))


def test_curve_at_zero_ties_and_knots_against_individual_copies():
    items={i:ceiling._Demand((),(used,5,4),(price,0))
           for i,(used,price) in enumerate([(5,17),(4,9),(9,16),(8,18),(6,0)])}
    order=sorted(items,key=lambda k:Fraction(items[k].fees[0],items[k].resources[0]),reverse=True)
    n={0:3,2:2,3:4,4:1}
    fn=rolling.curve(order,n,items,0)
    for capacity in range(86):
        val=ceiling._fractional([(items[k].fees[0],items[k].resources[0]) for k in n
                                 for _ in range(n[k])],capacity)
        assert fn(capacity)==val


def test_same_model_price_and_calendar_replay_are_distinct():
    items={0:ceiling._Demand((),(10,5,4),(200000,0))}
    events=[(0,0,0),(0,0,0),(86400,0,1),(172800,0,2),(172801,0,2)]
    contracts=[((15,9,6),100000),((50,50,50),350000)]
    n,peaks,count=rolling.measure(events,items,contracts)
    assert n==4
    # The larger vehicle accommodates all three dated copies at a fare of 350000.
    assert [r[0] for r in peaks]==[100000,250000,450000]
    assert [r[0] for r in count]==[0,0,1]


def test_empty_and_out_of_scope_lanes():
    result=rolling.report({},[(12,0,1)],[])
    assert result['hits']==0 and result['bounds']['oneCopy']['single']['maxFen'] is None
