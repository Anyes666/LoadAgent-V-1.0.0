"""Constructed cases exercise the PLE class before using it on the frozen sample."""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import pytest
from experiments.linyi_operations.archive import DESIGN as OPS
from experiments.linyi_service import native,inputs,cargo,calendar_check,lease_check,capacity_check,timeline,physics
from experiments.linyi_service.archive import DESIGN,WH,read


@pytest.fixture(scope='module')
def java(tmp_path_factory):
    d=tmp_path_factory.mktemp('workcell')
    code='public class Fixture {\n'+native.compile_source()+'\n'+(WH/'Fixture.java.txt').read_text(encoding='utf8')+'\n}\n'
    (d/'Fixture.java').write_text(code,encoding='utf8')
    libs=[Path.home()/'.m2/repository/com/fasterxml/jackson/core'/
          f'jackson-{a}/2.15.4/jackson-{a}-2.15.4.jar' for a in ('annotations','core','databind')]
    cp=os.pathsep.join(['.',*map(str,libs)])
    subprocess.run(['javac','-encoding','UTF-8','-cp',cp,'Fixture.java'],cwd=d,check=True,timeout=45)
    def execute(p,error=None):
        (d/'synthetic.json').write_text(json.dumps(p),encoding='utf8')
        r=subprocess.run(['java','-cp',cp,'Fixture','synthetic.json','result.json'],cwd=d,
                         capture_output=True,timeout=45)
        if error:
            assert r.returncode and error.encode() in r.stderr,r.stderr
            return
        assert r.returncode==0,r.stderr
        sc,=p['scenarios']
        record=read(d/'result.json')[sc['id']]
        x=record['result']
        assert record['clock']==sorted(set(record['clock'])) and record['clock'][-1]==x['last']
        rows=p['variants'][sc['branch']]
        fmt=p['warehouse']
        chart=calendar_check.inspect_calendar(x['orders'],rows,x['trips'],sc,p['vehicle'],fmt['calendar'])
        assert len(chart)==len(x['trips'])
        assert capacity_check.inspect_capacity(rows,x,sc,p['params'],p['flow'],fmt)['status']=='PASS'
        roles={**p['params']['pools'],**p['flow']['pools'],**fmt['extraPools']}
        use=lease_check.inspect_leases(x['ops'],x['locks'],roles,set(fmt['people']),x['last'])
        assert use['personS']>0
        timeline.clock(x,record['clock'],p['params'],p['flow'],roles)
        assert physics.inspect(p,sc,x,record['clock'])[0]['geometry']['release'] is False
        return x
    return execute


def item(i,kind,side='A',n=1):
    key=f'X{i:04d}'
    x=dict(id=key,stop='P',lane='L',kind=kind,side=side,scans=[i],hard=False,generic=False,flags=[],
           intakeN=1,reentry=kind=='NEW',pieces=n,weightG=n*20000,declaredMm3=n*250**3,units=[],reason=None)
    if kind=='HOLD':
        x['reason']='PENDING'
    elif kind=='NEW':
        x['units'],_,_=cargo.construct(x,'check')
    else:
        names=('ADMIT DWS FEED CELL ISSUE ASSEMBLE RECYCLE FILM RELEASE CART TRANSFER RETURN POSITION PRESENT LOAD'
              if kind=='AUTO' else 'FORM_SETUP FORM_PICK FORM_FIX FORM_TRANSFER POSITION FORM_PRESENT FORM_LOAD').split()
        x['units']=[dict(id=key+'.1',carrier='PALLET' if kind=='AUTO' else 'BAG',
             netG=20000*n,declaredMm3=n*250**3,first=1,last=n,pieces=n,tareG=27000,
             grossG=27000+20000*n,mm=[1200,1000,800],liftMm=105 if kind=='AUTO' else 85,
             times={k:25 for k in names})]
    return x


def example(sid='CHECK',rows=None):
    rows=rows or [item(1,'AUTO'),item(2,'FORM','B'),item(3,'NEW','B',7),item(4,'HOLD'),
                  dict(item(5,'HOLD'),hard=True,reason='ISOLATE',flags=['RISK'])]
    sc=next(s for s in inputs.panels() if s['id']==sid)
    params=read(WH/'scenario.json')['params']
    params['stopLanes']={'P':'L'}
    return dict(origin='SYNTHETIC_TEST',scenarios=[sc],tickets=rows,variants={sc['branch']:rows},
                params=params,warehouse=deepcopy(DESIGN['warehouse']),flow=deepcopy(OPS['flow']),
                vehicle=dict(mm=[17500,2450,3000],door_mm=[2400,2900],payload_g=40000000,limit_mm3=128625000000),
                realRelease=False,production=False,optimization=False)


def test_combined(java):
    p=example()
    x=java(p)
    assert x==java(p)
    v,=x['trips']
    assert v['slot']==66 and v['close']==v['call']==86400 and len(v['units'])==4 and v['mixed']
    assert [o['zone'] for o in x['orders']]==[None,None,'WAIT','WAIT','ISO']
    assert all(r['handed'] for r in x['orders'][3:])
    assert {r[1] for r in x['ops']}>={'GAUGE','BUILD','BIND','DOLLY','ACCEPT','PRESENT','LOAD','REPACK','HANDOFF'}
    assert 0<x['orders'][2]['ready']<x['orders'][2]['floorOut']<v['exit']


@pytest.mark.parametrize('sid',['TWELVE','SEPARATE','TRACE','BRIDGE','BUFFER'])
def test_group(java,sid):
    rows=[item(i,'FORM',side) for i,side in enumerate(('A','B','A'),1)]
    x=java(example(sid,rows))
    assert len(x['trips'])==(2 if sid=='SEPARATE' else 1)
    assert sum(r[1]=='ACCEPT' for r in x['ops'])==int(sid!='SEPARATE')
    assert x['trips'][0]['close']==(43200 if sid=='TWELVE' else 86400)


def test_finite_resources(java):
    rows=[item(i,'NEW','A',7) for i in range(1,11)]
    p=example(rows=rows)
    p['warehouse']['supplier']['TOTE']=14
    p['warehouse']['floorLimits'][2]=3
    x=java(p)
    assert len(x['trips'])==4 and max(r['reserved'] for r in x['orders'])>=259200
    assert x['last']>259200 and x['cuts'][-1][1]<len(rows)
    assert len([r for r in x['ops'] if r[1]=='BIND'])==20


def test_next_slot(java):
    rows=[item(i,'AUTO') for i in range(1,10)]
    p=example(rows=rows)
    for j,b in enumerate(rows):
        b['stop']=f'P{j}';p['params']['stopLanes'][b['stop']]='L'
    x=java(p)
    assert [v['call'] for v in x['trips']]==6*[86400]+3*[93600]
    assert [o[1] for o in x['ops']].count('SUPPLY')==1


@pytest.mark.parametrize('case,msg',[('risk','ineligible order'),('money','research only'),('split','incomplete ticket'),
   ('inventory','no room or stock'),('handover','ineligible order'),('shape','single ticket layout'),
   ('duplicate','duplicate or non-day'),('piece','piece order'),('counter','unit quantity')])
def test_fail_closed(java,case,msg):
    p=example();b=p['tickets'][2];u=b['units'][0]
    if case=='risk': b['hard']=True
    if case=='money': p['fees']={}
    if case=='split': b['units'].pop()
    if case=='inventory': p['warehouse']['supplier']['TOTE']=6
    if case=='handover': b['reentry']=False
    if case=='shape': u['mm'][1]=2301
    if case=='duplicate': p['tickets'].append(deepcopy(b))
    if case=='piece': u['first']=2
    if case=='counter': u['last']=3
    java(p,msg)
