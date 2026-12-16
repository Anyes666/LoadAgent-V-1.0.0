"""Small constructed orders only. Enterprise data must use the frozen native PLE run."""
from copy import deepcopy
from pathlib import Path
import json
import os
import subprocess
import pytest
from experiments.linyi_operations import native, inputs, intake_audit, calendar_audit
from experiments.linyi_operations.archive import OLD, DESIGN, read


@pytest.fixture(scope='module')
def java(tmp_path_factory):
    folder=tmp_path_factory.mktemp("fixtures")
    source='public class Fixture {\n'+native.compile_source()+'\n'+(OLD/'Fixture.java.txt').read_text(encoding='utf8')+'\n}\n'
    (folder/'Fixture.java').write_text(source,encoding='utf8')
    libs=[Path.home()/'.m2/repository/com/fasterxml/jackson/core'/
          f'jackson-{a}/2.15.4/jackson-{a}-2.15.4.jar' for a in ('annotations','core','databind')]
    cp=os.pathsep.join(['.',*map(str,libs)])
    subprocess.run(['javac','-encoding','UTF-8','-cp',cp,'Fixture.java'],cwd=folder,check=True,timeout=45)
    def evaluate(p,fail=None):
        (folder/'synthetic.json').write_text(json.dumps(p),encoding='utf8')
        r=subprocess.run(['java','-cp',cp,'Fixture','synthetic.json','result.json'],cwd=folder,
                         capture_output=True,timeout=45)
        if fail:
            assert r.returncode and fail.encode() in r.stderr, r.stderr
            return
        assert not r.returncode,r.stderr
        out=read(folder/'result.json')
        s,=p['scenarios']
        v=out[s['id']]
        x=v['result']
        assert v['clock']==sorted(set(v['clock'])) and v['clock'][-1]==x['last']
        assert intake_audit.verify(p,s,x)['status']=='PASS'
        assert calendar_audit.verify(p,s,x)['status']=='PASS'
        return v
    return evaluate


def ticket(i,mode,count=1):
    label=f'X{i:04d}'
    route={'AUTO':'CONDITIONAL','HOLD':'REVIEW','FORM':'FORM'}[mode]
    names=('ADMIT DWS FEED CELL ISSUE ASSEMBLE RECYCLE FILM RELEASE CART TRANSFER RETURN POSITION PRESENT LOAD'
           if mode=='AUTO' else 'FORM_SETUP FORM_PICK FORM_FIX FORM_TRANSFER POSITION FORM_PRESENT FORM_LOAD').split()
    units=[] if mode=='HOLD' else [dict(id=f'{label}.{j+1}',carrier='PALLET' if mode=='AUTO' else 'BAG',
           mm=[1200,1000,900],netG=3000,grossG=30000,tareG=27000,declaredMm3=100000000,pieces=1,
           times={k:35 for k in names}) for j in range(count)]
    return dict(id=label,kind=mode,reason=route if mode=='HOLD' else None,route=route,lane='L01',stop='L01-P01',
                flags=[],hint='NORMAL',scans=[i,i+2,i+4],units=units,pieces=count,weightG=3000*count,declaredMm3=count*100000000)


def scenario(sid='JOIN'):
    p=read(OLD/'scenario.json')
    sc=next(q for q in inputs.switches() if q['id']==sid)
    p['params']['stopLanes']={'L01-P01':'L01'}
    rows=[ticket(1,'AUTO',2),ticket(2,'FORM'),ticket(3,'HOLD'),ticket(4,'HOLD'),ticket(5,'FORM')]
    rows[3]['flags']=['RISK']
    new=[dict(deepcopy(t),hard=bool(t['flags']),signals=['LEGACY_RISK'] if t['flags'] else [],generic=False,
              intakeN=1,reentry=i==4) for i,t in enumerate(rows)]
    rows[4].update(kind='HOLD',reason='FORM_LIMIT',units=[])
    vehicles={k:dict(mm=[length,2450,3000],door_mm=[2400,2900],limit_mm3=49980000000,payload_g=10000000)
              for k,length in zip(dict.fromkeys(DESIGN['fleet']['pattern']),[6800,9600,13750,17500])}
    p.update(origin='SYNTHETIC_TEST',scenarios=[sc],design=deepcopy(DESIGN),tickets=rows,
             variants={sc['branch']:new},vehicles=vehicles)
    return p


def test_combined_custody(java):
    p=scenario()
    v=java(p)
    x=v['result']
    assert v==java(p)
    tr,=x['trips']
    assert tr['decks']==[2] and tr['dividers']==[3] and tr['slot']==6
    assert tr['vehicle']=='6.8米' and tr['lengthMm']==3600
    assert [row['zone'] for row in x['orders']]==[None,None,'WAIT','ISO','WAIT']
    assert x['orders'][-1]['reentry'] and x['orders'][-1]['handed'] is None
    assert x['cuts'][-1]==[259200,3,2,2,2,0]
    assert {r[1] for r in x['ops']} >= {'REPACK','REJOIN','HANDOFF','BEAM','PARTITION','EXAM','PUT'}


@pytest.mark.parametrize('sid',['RETURN','FLEET','MIX','TIER','FOUR','STRICT'])
def test_calendars(java,sid):
    x=java(scenario(sid))['result']
    assert sum(bool(t['decks']) for t in x['trips'])==int(sid=='TIER')
    assert sum(bool(t['dividers']) for t in x['trips'])==int(sid=='MIX')
    assert len(x['trips'])==(1 if sid=='MIX' else 2)


def test_area_and_handoff_wait(java):
    p=scenario()
    p['design']['flow']['limits']['WAIT'][2]=1
    p['design']['flow']['handoff'][2]=1
    x=java(p)['result']
    assert {q['confirm'] for q in x['orders'] if q['handed']}=={14400,28800}
    assert x['orders'][4]['zoneAt']>=x['orders'][2]['handed']


@pytest.mark.parametrize('case,problem',[
    ('release','research only'),('risk','ineligible order'),('supply','incomplete ticket'),
    ('total','incomplete ticket'),('door','no calendar offer'),('oversize','order exceeds area IN'),
    ('fees','research only'),('split','source changed'),('intercept','missing isolation')])
def test_rejections(java,case,problem):
    p=scenario()
    r=p['variants']['return']
    if case=='release': p['realRelease']=True
    if case=='risk': r[0]['hard']=True
    if case=='supply': p['params']['stock']['PALLET']=1
    if case=='total': r[0]['units'].pop()
    if case=='door':
        for v in p['vehicles'].values(): v['door_mm'][0]=999
    if case=='oversize':
        for t in (p['tickets'][2],r[2]): t.update(declaredMm3=300*10**9,intakeN=150)
    if case=='fees': p['fees']={}
    if case=='split': r[1]['pieces']+=1
    if case=='intercept': r[3]['hard']=False
    java(p,problem)
