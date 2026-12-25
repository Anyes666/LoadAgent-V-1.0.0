"""Synthetic arithmetic check; no third-party dependencies or user data."""
from fractions import Fraction as F

NOW, FIT, NO_ARRIVAL, DOES_NOT_FIT = map(F, (280,130,360,390))

def expected_wait(p, q):
    p, q = F(p), F(q)
    assert 0 <= p <= 1 and 0 <= q <= 1
    return (1-p)*NO_ARRIVAL + p*q*FIT + p*(1-q)*DOES_NOT_FIT

def break_even_arrival(q):
    # Compare against dispatch now, not against a hindsight optimizer.
    gain_per_arrival = NO_ARRIVAL - (q*FIT + (1-q)*DOES_NOT_FIT)
    if gain_per_arrival <= 0:
        return None
    return (NO_ARRIVAL - NOW) / gain_per_arrival

if __name__ == "__main__":
    for q in map(F, ("1", "0.9", "0.6", "0.4")):
        p = break_even_arrival(q)
        if p is not None and p <= 1:
            assert expected_wait(p,q) == NOW
        print(f"p(arrival) for fit fraction q={float(q):g}, break-even: {float(p):.4f}" if p is not None and p < 1 else f"q={float(q):g}: waiting never strictly cheaper")
    p,q=F("0.9"),F("0.4")
    volume_only_estimate=expected_wait(p,1)-NOW
    true_joint_value=expected_wait(p,q)-NOW
    assert volume_only_estimate == -127 and true_joint_value == F("13.4")
    print(f"Example: ignoring fit {float(volume_only_estimate):+.2f}; actual expected difference {float(true_joint_value):+.2f} yuan")
