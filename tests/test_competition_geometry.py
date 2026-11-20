"""The public order template and its independent geometry gate must agree."""
from io import BytesIO
from pathlib import Path

import pytest
from openpyxl import load_workbook
from backend import parse
from workbench.competition.input import NATIVE, SAMPLE, SHEET, orders


def import_with(change):
    book=load_workbook(SAMPLE)
    change(book)
    buf=BytesIO()
    book.save(buf)
    book.close()
    return parse(buf.getvalue(),'规格.xlsx')


def set_cell(sheet,address,value):
    def edit(book):
        book[sheet][address].value=value
    return edit


@pytest.mark.parametrize(('edit','message'),[
    (lambda b:b[SHEET].delete_cols(3),'新版单表订单模板'),
    (set_cell(SHEET,'D2',None),'外长厘米'),
    (set_cell(SHEET,'Q2',None),'尺寸来源'),
    (set_cell(SHEET,'E2','=100/2'),'外宽厘米'),
    (set_cell(SHEET,'F2',0),'外高厘米'),
    (set_cell(SHEET,'L2',0),'卸货顺序'),
    (set_cell(SHEET,'J2','否认'),'顶部可压'),
    (set_cell(SHEET,'K2',15),'禁压'),
    (set_cell(SHEET,'R2','危险品'),'R013'),
    (set_cell(SHEET,'S2','圆柱体'),'R014'),
    (set_cell(SHEET,'B3','DEMO-001-U1'),'重复'),
    (set_cell(SHEET,'C2',None),'包装类型'),
    (set_cell(SHEET,'C2','随便选一个'),'包装类型'),
    (set_cell(SHEET,'G2',0),'单元毛重'),
    (set_cell(SHEET,'H2',-1),'内部件数'),
    (set_cell(SHEET,'M3','长春'),'须一致'),
    (set_cell(SHEET,'P3',1000),'整票收入不一致'),
])
def test_incomplete_and_contradictory_rows_block_the_import(edit,message):
    with pytest.raises(ValueError,match=message):
        import_with(edit)


def test_manifest_has_two_distinct_units_per_order_and_accepts_a_declared_cube():
    def edit(book):
        s=book[SHEET]
        for column in 'DEF':s[f'{column}3']=45
        s['Q3']='实测'
        s['P3']=s['P2'].value
    plan=import_with(edit)
    source=orders(None,plan)[0][0]
    a,b=source['hus']
    assert source['revenue']==85 and source['pieces']==5 and source['kg']==110
    assert (a['packaging_kind'],b['packaging_kind'])==('standard-pallet','parcel')
    assert (a['l'],a['w'],a['h'])==(1.2,.8,.64)
    assert (b['l'],b['w'],b['h'])==(.45,.45,.45)
    assert b['dimension_source']=='实测' and a['unload_seq']==b['unload_seq']==1
    assert source['m3']==pytest.approx(1.2*.8*.64+.45**3)
    with pytest.raises(ValueError,match='旧版'):
        orders(None,{**plan,'contract':'competition-orders-v1'})


def test_mixed_stops_blockers_and_cumulative_strength(monkeypatch):
    engine=Path(__file__).resolve().parents[1]/'warehouse_execution/competition_docks/economic_20h'
    monkeypatch.syspath_prepend(str(engine))
    from batch_pack import pack_orders,certify_orders
    from constraints import ordered_check,Rejected
    from loading_sequence import DEFAULT_TRUCK,sequence

    def order(i,stop,kg,length=1.8,bearing=0):
        unit=dict(id=i,pieces=1,kg=kg,l=length,w=.9,h=.4,unload_seq=stop,
                  shape='box',category='general',fragile=False,can_stack=bearing>0,max_top_load_kg=bearing)
        return dict(id=i,route='兰州',pieces=1,kg=kg,m3=length*.9*.4,hus=[unit])
    def placed(o,x,z,seq):
        h=o['hus'][0]
        return dict(cargo_id=o['id'],x=x,y=75,z=z,dim_x=h['l']*100,dim_y=90,dim_z=40,orientation=0,load_seq=seq)
    early,late=order('early',1,100),order('late',2,100)
    batch=[late,early]
    hu={o['id']:o['hus'][0] for o in batch}
    # An individual unit longer than the truck is ineligible despite fitting its volume budget.
    too_long=order('long',1,1,length=14)
    ids,layout=pack_orders([too_long,*batch])
    assert set(ids)==set(hu)
    arranged=sequence(layout,hu)
    ordered_check(arranged,hu,DEFAULT_TRUCK)
    _,checks=certify_orders(batch,arranged,'T',NATIVE)
    assert len(checks)==14
    blocked=[placed(early,700,0,1),placed(late,500,0,2)]
    with pytest.raises(Rejected,match='UNLOAD_BLOCKED'):ordered_check(blocked,hu,DEFAULT_TRUCK)
    with pytest.raises(ValueError,match='R006'):certify_orders(batch,blocked,'T',NATIVE)
    with pytest.raises(Rejected,match='FORBIDDEN_STACK'):
        ordered_check([placed(late,600,0,1),placed(early,600,40,2)],hu,DEFAULT_TRUCK)
    base,middle,top=order('base',3,100,bearing=60),order('mid',2,40,bearing=30),order('top',1,25)
    with pytest.raises(Rejected,match='STACK_BEARING'):
        ordered_check([placed(base,600,0,1),placed(middle,600,40,2),placed(top,600,80,3)],
                      {o['id']:o['hus'][0] for o in [base,middle,top]},DEFAULT_TRUCK)
