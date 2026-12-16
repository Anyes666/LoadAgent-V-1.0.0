"""Synthetic cargo. Never import a workbook into these tests."""
from math import prod
import pytest
from experiments.linyi_service import cargo,unit_check

TRUCK=dict(mm=[17500,2450,3000],door_mm=[2400,2900],payload_g=40000000,limit_mm3=128625000000)


def ticket(n,g,v):
    return dict(id='X0001',pieces=n,weightG=g,declaredMm3=v,kind='HOLD',units=[],hard=False,
                reason='UNRESOLVED',flags=[],generic=False,reentry=False,scans=[123],intakeN=1,
                lane='L',stop='P')


def tag(**kw):
    return dict(dict(hint='COMPACT',redFlags=[],group='REMAINDER',hard=False,generic=False),**kw)


@pytest.mark.parametrize('r',[1,2])
@pytest.mark.parametrize('volume',[1,125,126,250,10**6,10**6+1,10**14+1])
def test_module(volume,r):
    x,y,z=cargo.parcel(volume,r)
    assert y==z and x==r*z and z%5==0 and (z-5)**3*r<volume<=x*y*z


@pytest.mark.parametrize('n,w,v,family,groups',[
    (8,200000,8*310**3,'TOTE',2),(8,200000,8*310**3+1,'LOOSE',3),
    (1,25001,300**3,'SKID',1),(1,25000,650**3,'LOOSE',1),
    (1,25000,650**3+1,'SKID',1),(1,450000,900**3,'SKID',1),
    (9,27000,9*200**3,'SKID',1),(11,99000,11*201**3+3,'SKID',1),
    (8,40013,8*205**3+11,'TOTE',2),
])
def test_carrier(n,w,v,family,groups):
    b=ticket(n,w,v)
    row,meta=cargo.version(b,tag(),'IN_RANGE_BOTH','A','check',TRUCK)
    assert meta['projectedFamily']==family and len(row['units'])==groups
    assert row['kind']=='NEW' and row['reentry'] and sum(u['netG'] for u in row['units'])==w
    assert sum(u['declaredMm3'] for u in row['units'])==v
    assert all(prod(u['mm'])>=u['declaredMm3'] for u in row['units'])
    assert unit_check.check_bill(row,TRUCK,cargo.RULE)['checkedPieces']==n


@pytest.mark.parametrize('n,w,v,expected',[
    (1,450001,900**3,'HEAVY'),(1,100000,951**3,'OVERSIZE'),(1,100,500**3,'DENSITY'),
    (1,16000,100**3,'DENSITY'),(3,1,100000,'SUBGRAM'),(41,8200000,41*900**3,'STOCK'),
    (29,5800000,29*900**3,'WHOLE')
])
def test_full_failure(n,w,v,expected):
    row,_=cargo.version(ticket(n,w,v),tag(),'IN_RANGE_BOTH','B','check',TRUCK)
    assert row['reason']==expected and not row['units'] and row['kind']=='HOLD' and not row['reentry']


@pytest.mark.parametrize('branch',cargo.BRANCHES)
def test_limits(branch):
    b=ticket(1,12500,250**3)
    assert cargo.gate(b,tag(redFlags=['FRAGILE']),'IN_RANGE_BOTH',branch)=='ISOLATE'
    assert cargo.gate(b,tag(group='CASE_WORD'),'IN_RANGE_BOTH',branch)=='CASE_WORD'
    assert cargo.gate(b,tag(hint='SHAPE'),'IN_RANGE_BOTH',branch)=='SHAPE'
    assert cargo.gate(b,tag(hint='AMBIGUOUS'),'IN_RANGE_BOTH',branch)=='AMBIGUOUS'
    assert bool(cargo.gate(b,tag(),'LOW_SUPPORT',branch))==(branch in ('core','trace'))
    b['generic']=True
    assert bool(cargo.gate(b,tag(generic=True,group='GENERIC'),'NO_REFERENCE',branch))==(branch!='generic')
    b['reason']=None
    assert cargo.gate(b,tag(generic=True,group='OUTSIDE'),'IN_RANGE_BOTH',branch)=='GENERIC'
