"""Synthetic input and CSV round-trip failures. Never open a real workbook in these tests."""
from copy import deepcopy
from datetime import datetime
import csv
import pytest
from openpyxl import Workbook
from experiments.linyi_warehouse import extract, lineage


def example(tmp,change=""):
    book=Workbook()
    sheet=book.active
    sheet.title="测试"
    sheet.append(["开单时间","体积","件数","重量","净运费","运单号","目的网点","单票毛利","合计运费","结算干线费"])
    dt=datetime(2026,4,1,13)
    r=[dt,.222,2,4.612,45.02,"A","V",None,80.5,25.16]
    sheet.append(r)
    sheet.append([dt,1,3,5,None,"B","OTHER"])
    sheet.append([datetime(2026,4,2),1,3,5,None,"C","V"])
    if change=="extra":
        sheet.append(r)
    if change=="header":
        sheet["K1"]="开单时间"
    path=tmp/"example.xlsx"
    book.save(path)
    refs={2:dict(sheet="测试",ticket="C1")}
    cohort={"C1":dict(stop="S",pieces=2,weightG=4612,declaredMm3=222000000)}
    prices={"C1":dict(freightFen=8050,netFreightFen=4502,settledLineFen=2516,reportedTicketFen=None)}
    return path,{"V":"S"},refs,cohort,prices,"2026-04-01"


def test_dated_rows_and_missing_prices(tmp_path):
    assert lineage.crosscheck(*example(tmp_path))=={"datedRows":2,"matched":1,"outside":1}


@pytest.mark.parametrize("issue",["extra","header","sheet","pieces","weightG","declaredMm3","stop","reportedTicketFen","freightFen"])
def test_fail_closed(tmp_path,issue):
    args=example(tmp_path,issue)
    if issue in args[3]["C1"]:
        args[3]["C1"][issue]=1
    if issue in args[4]["C1"]:
        args[4]["C1"][issue]=0
    if issue=="sheet":
        args[2][2]["sheet"]="other"
    with pytest.raises(ValueError):
        lineage.crosscheck(*args)


def ticket():
    a=dict(pieces=3,weight_g=301,declared_mm3=700)
    b=dict(id="A",kind="AUTO",flags=[],pieces=3,weightG=301,declaredMm3=700,units=[
        dict(id="A.1",first=1,last=2,pieces=2,netG=201,declaredMm3=467,grossG=221,tareG=20),
        dict(id="A.2",first=3,last=3,pieces=1,netG=100,declaredMm3=233,grossG=120,tareG=20)])
    return b,a


def test_unit_shares():
    b,c=ticket()
    lineage.check_units(b,c)
    for code in ("first","last","netG","declaredMm3","grossG","tareG"):
        v=deepcopy(b)
        v["units"][1][code]+=1
        with pytest.raises(ValueError):
            lineage.check_units(v,c)
    for data in (dict(flags=["FLUID"]),dict(kind="HOLD",reason="SCOPE"),dict(units=b["units"][:1])):
        with pytest.raises(ValueError):
            lineage.check_units(dict(b,**data),c)


@pytest.mark.parametrize("formula",["@REF","  =1+1","+cmd","\t-1"])
def test_unsafe_text(formula):
    with pytest.raises(ValueError):
        extract.safe(formula)


def test_preserve_missing_negative_and_quoted(tmp_path):
    path=tmp_path/"out.csv"
    assert extract.csv_table(path,"A B C D",[[None,-10,"a,b",["A","B"]]])==1
    with path.open(encoding="utf-8-sig",newline="") as f:
        assert list(csv.reader(f))[1]==["","-10","a,b",'["A","B"]']
    with pytest.raises(FileExistsError):
        extract.csv_table(path,"X",[[1]])
    with pytest.raises(ValueError):
        extract.csv_table(tmp_path/"other.csv","A A",[[None,0]])
