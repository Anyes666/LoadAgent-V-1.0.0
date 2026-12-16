"""Mutation tests on native structured outputs of a bounded, constructed fixture."""
from copy import deepcopy
import pytest
from test_linyi_operations_hub import java, scenario
from experiments.linyi_operations import checks, ledger, native
from experiments.linyi_operations.archive import read,OLD


@pytest.fixture(scope='module')
def mini(java):
    p=scenario()
    return p,java(p)


def inspect(p,o):
    return checks.inspect(p,p['scenarios'][0],o['result'],o['clock'])


def example(p,v):
    prices={q['id']:dict(freightFen=100000,netFreightFen=90000,
         settledLineFen=30000,reportedTicketFen=None if i==0 else 1) for i,q in enumerate(p['tickets'])}
    stations={'L01-P01':dict(n=2,median_s=600,min_s=300,max_s=900,paired_before_cutoff_n=0)}
    return ledger.operating(p,p['scenarios'][0],v['result'],prices,stations,read(OLD/'scenario.json')['downstream'])


def test_integration_and_dual_income(mini):
    p,o=mini
    got=inspect(p,o)
    assert got['status']=='PASS' and got['units']==4 and got['capacity_peak']['STAGE']==4
    x,detail=example(p,o)
    assert x['shipped']==3 and x['transferred']==2 and x['reentry']==1
    assert x['commercial']['grossZeroQuoteCount']==1 and x['commercial']['netZeroQuoteCount']==0
    tr,=detail['trips']
    assert tr['grossRoomFen']==0 and tr['netRoomFen']==-30000 and tr['reportedTicketFen'] is None
    assert tr['reportedVehicleMarginFen'] is tr['actualQuoteFen'] is tr['actualReceipt'] is None
    assert tr['mountG']==95000 and tr['mountServiceS']==211
    assert tr['receiptProxy']==tr['exit']+600+300+360+211+180
    assert tr['outerMm3']==4*1200*1000*900+1200*1000*100+50*1400*1600
    assert x['snapshots'][2]['AExternalOver']==2 and x['snapshots'][2]['AOnTime']==3
    assert all(q['onTimeS'] is None for q in detail['orders'] if q['handed'])
    assert ledger.match(detail,detail)['equal']==3 and ledger.match(detail,detail)['leadDeltaS']==0
    assert sum(x['areas']['WAIT']['integral'][2:])==sum(q['zoneOut']-q['zoneAt'] for q in detail['orders'] if q['zone']=='WAIT')


@pytest.mark.parametrize('problem',[
    'slot','timedrop','clockextra','omission','volume','unitid','role','overlap','z','gross','early','scan',
    'lease','unexplained','extra','released','wrongowner','supply','clockdupe','blocked','scanbegin','missingjob',
    'trip','falsehandoff','lostarea','badbase','presorted'])
def test_corruption_rejected(mini,problem):
    p,v=deepcopy(mini)
    r=v['result']
    trip=r['trips'][0]
    job=lambda op: next(x for x in r['ops'] if x[1]==op)
    if problem=='slot': trip['slot']+=1
    if problem=='timedrop': v['clock'].remove(job('CELL')[4])
    if problem=='clockextra':
        v['clock'].append(259199)
        v['clock'].sort()
    if problem=='omission': r['orders'].pop()
    if problem=='volume': p['variants']['return'][0]['units'][1]['declaredMm3']+=1
    if problem=='unitid': trip['units'][1]=trip['units'][0]
    if problem=='role': job('POSITION')[-1][-1]='RIG.1'
    if problem=='overlap': r['locks'].append(r['locks'][0])
    if problem=='z': trip['placements'][1][3]=1250
    if problem=='gross': trip['grossG']-=1
    if problem=='early': r['orders'][0]['ready']-=3
    if problem=='scan': r['orders'][1]['scan']-=1
    if problem=='lease': next(x for x in r['locks'] if x[1].startswith('STAGE.'))[3]=job('POSITION')[4]
    if problem=='unexplained': job('FORM_SETUP')[2]=0
    if problem=='extra': job('DWS')[5].append('MAG.1')
    if problem=='released': r['release']=True
    if problem=='wrongowner': next(x for x in r['locks'] if x[1]=='BELT.1')[0]='T0001'
    if problem=='supply': r['stock'].pop()
    if problem=='clockdupe': v['clock'].append(v['clock'][-1])
    if problem=='blocked': p['variants']['return'][0]['hard']=True
    if problem=='scanbegin': r['orders'][1]['scanStart']+=1
    if problem=='missingjob': r['ops'].remove(job('RETURN'))
    if problem=='trip': trip['orders'].reverse()
    if problem=='falsehandoff': r['orders'][3]['exit']=r['orders'][3]['handed']
    if problem=='lostarea': r['orders'][2]['zoneOut']=r['orders'][2]['confirm']
    if problem=='badbase': p['tickets'][1]['lane']='L02'
    if problem=='presorted': r['ops'][0],r['ops'][-1]=r['ops'][-1],r['ops'][0]
    with pytest.raises(ValueError):
        inspect(p,v)


def test_48_strict_and_unstarted():
    rows=[dict(exit=e,scan=0,scanStart=s,segments=[['upstream',0,s],['screen',s,999999]],handed=None)
          for e,s in [(172800,0),(172801,1),(None,180000)]]
    snap=ledger.cut(rows,172801,172800)
    assert (snap['AOnTime'],snap['ALate'],snap['AOpenOver'],snap['AExcessS'])==(1,1,1,2)
    assert (snap['SOnTime'],snap['SLate'],snap['SNotStarted'],snap['SExposure'])==(2,0,1,0)


def test_no_implicit_zero():
    assert ledger.stats([])['sum'] is None
    good=dict(freightFen=0,netFreightFen=0,settledLineFen=None,reportedTicketFen=None)
    assert ledger.income([good])['settledLineFen'] is None
    for bad in [1.01,True,None,-1]:
        with pytest.raises(ValueError):
            ledger.income([dict(good,freightFen=bad)])


def test_model_contract_is_reduced():
    from experiments.linyi_operations.inputs import switches
    from experiments.linyi_operations.archive import DESIGN
    p=dict(design={k:DESIGN[k] for k in ('version','fleet','flow')},scenarios=switches(),variants={
        k:[] for k in ('old','trim','scaled','return','strict')})
    assert set(native.subset(p,'B')['variants'])=={'return','strict'}
    assert len(native.subset(p,'A')['scenarios'])==6
    p['design']['money']={'fee':123}
    with pytest.raises(ValueError):
        native.subset(p,'B')
