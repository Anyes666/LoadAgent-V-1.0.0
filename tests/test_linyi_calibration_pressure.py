import pytest
from experiments.linyi_calibration.pressure import price_limit,duration

def test_duration_handles_exact_reuse_and_full_time():
    a=[10,30,1]
    slots=[(5,1,a),(10,1,a),(10,-1,a),(14,-1,a)]
    assert duration(slots,20,[10,40,2])==dict(seconds=[90,270,9],peak=a,fullSeconds=9,over90Seconds=9)

def test_full_zone_requires_zero_net_balance():
    with pytest.raises(ValueError):
        duration([(2,1,[90,1,1])],10,[100,3,3])

def test_ninety_percent_does_not_imply_full():
    a=[90,1,1]
    z=duration([(5,1,a),(8,-1,a)],12,[100,3,3])
    assert z["over90Seconds"]==3 and z["fullSeconds"]==0

def test_cent_rounded_exposure_on_two_contracts():
    assert price_limit([1,1],2)==dict(lastPositiveBp=4999,netFen=2,nextFen=0)
    assert price_limit([10_000],12_001)==dict(lastPositiveBp=12000,netFen=1,nextFen=0)
