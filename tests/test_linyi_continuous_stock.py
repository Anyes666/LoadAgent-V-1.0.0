"""Reproduce the former confusion between floor columns and tote withdrawals."""
import pytest
from experiments.linyi_continuous import inputs,capacity


def test_tote_issue_vs_footprint():
    units=[dict(carrier="TOTE",first=1,last=4,pieces=4),dict(carrier="TOTE",first=5,last=7,pieces=3)]
    assert inputs.stock_need(units)=={"TOTE":7}
    assert inputs.stock_need([dict(u,carrier="LOOSE") for u in units])=={"LOOSE":2}
    row=dict(zone="IN",send=True,blocks=[[1,[]],[0,[]],[1,[]],[2,[]]],
             scanOffset=1,raw=[3,5,1],floor=[3,5,2],units=units,stock={"TOTE":2})
    with pytest.raises(ValueError,match="装具领用与件序不符"):
        capacity._template(row,{},{"TOTE":160},0)
    row["stock"]={"TOTE":7}
    with pytest.raises(ValueError,match="备货场须按票预占"):
        capacity._template(row,{},{"TOTE":160},0)
    row["floor"][2]=1
    capacity._template(row,{},{"TOTE":160},0)
