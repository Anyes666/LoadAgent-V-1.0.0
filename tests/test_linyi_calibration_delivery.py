from fractions import Fraction
import random
import pytest
from experiments.linyi_calibration import verify_delivery as v, tables


def test_archive_hash_drift(tmp_path):
    f=tmp_path/"材料.md"
    f.write_text("初始",encoding="utf-8")
    h={f.name:v.signature(f)}
    assert v.check_files(tmp_path,h)==1
    f.write_text("更改",encoding="utf-8")
    with pytest.raises(ValueError):
        v.check_files(tmp_path,h)


def test_index_cannot_escape(tmp_path):
    child=tmp_path/"zip"
    child.mkdir()
    f=tmp_path/"邻居"
    f.write_bytes(b"foreign")
    with pytest.raises(ValueError):
        v.check_files(child,{"../邻居":v.signature(f)})


@pytest.mark.parametrize("mass,cube,cost,den,out",[
    (1000000,100000000,5,2,3),(300,3200000000,1,2,1),
    (2000000,6400000000,1,3,1),(1000000,2000000000,0,1,0)])
def test_independent_invoice(mass,cube,cost,den,out):
    assert v.bill(mass,cube,cost,den)==out


def test_independent_exact_rates():
    rng=random.Random(8411)
    for _ in range(200):
        mass=rng.randint(1,30000000)
        cube=rng.randint(1,70000000000)
        price=rng.randrange(10000,1000000)
        denom=rng.randint(1,500)
        rate=Fraction(price,denom)
        bill=rate*max(Fraction(mass,10**6),Fraction(cube*5,16*10**9))
        assert int(bill+Fraction(1,2))==v.bill(mass,cube,price,denom)


def test_sheet_roundtrip_and_refuse_overwrite(tmp_path):
    f=tmp_path/"test.csv"
    assert tables.sheet(f,"甲 乙",[[1,"B"],[3,"Y"]])==2
    assert list(v.rows(f))[0]=={"甲":"1","乙":"B"}
    with pytest.raises(FileExistsError):
        tables.sheet(f,"甲 乙",[[1,"X"]])


@pytest.mark.parametrize("entry",[" =SUM(1,1)","@X","+3","\t-5"])
def test_unsafe_text_not_exported(tmp_path,entry):
    with pytest.raises((ValueError,AssertionError,RuntimeError)):
        tables.sheet(tmp_path/"out.csv","甲",[[entry]])
