"""Exercise C1 with generated packs only, before any enterprise retry."""
import json
import os
import subprocess
from pathlib import Path
from copy import deepcopy
from importlib.util import spec_from_file_location,module_from_spec

import pytest
from experiments.linyi_service import native,cargo,box_verify,box_cycles
from experiments.linyi_service.archive import WH,read

_spec=spec_from_file_location('old_fixtures',Path(__file__).with_name('test_linyi_service_hub.py'))
examples=module_from_spec(_spec)
_spec.loader.exec_module(examples)


@pytest.fixture(scope='module')
def fixture(tmp_path_factory):
    d=tmp_path_factory.mktemp('separate')
    cp=os.pathsep.join(['.',*[str(Path.home()/'.m2/repository/com/fasterxml/jackson/core'/
          f'jackson-{a}/2.15.4/jackson-{a}-2.15.4.jar') for a in ('annotations','core','databind')]])
    for name,source in [('corrected',box_cycles.compile_source()),('legacy',native.compile_source())]:
        work=d/name
        work.mkdir()
        code='public class Fixture {\n'+source+'\n'+(WH/'Fixture.java.txt').read_text(encoding='utf8')+'\n}\n'
        (work/'Fixture.java').write_text(code,encoding='utf8')
        subprocess.run(['javac','-encoding','UTF-8','-cp',cp,'Fixture.java'],cwd=work,check=True,timeout=45)
    def execute(p,mode='corrected'):
        folder=d/mode
        (folder/'synthetic.json').write_text(json.dumps(p),encoding='utf8')
        subprocess.run(['java','-cp',cp,'Fixture','synthetic.json','result.json'],cwd=folder,
                       check=True,capture_output=True,timeout=40)
        r=read(folder/'result.json')['CHECK']
        return r['result'],r['clock']
    return execute


def make(n):
    b=examples.item(2,'NEW','B',n)
    b['weightG']=22105*n+1
    b['declaredMm3']=n*400**3
    b['units'],why,_=cargo.construct(b,'check')
    assert not why and all(u['carrier']=='LOOSE' for u in b['units'])
    return examples.example(rows=[examples.item(1,'AUTO'),b,examples.item(3,'FORM'),examples.item(4,'NEW','A',2)])


@pytest.mark.parametrize('n',[1,2,3,4,7,8])
def test_loose_drives_n_times(fixture,n):
    p=make(n)
    x,t=fixture(p)
    result,_,_,path=box_verify.inspect(p,p['scenarios'][0],x,t)
    before,old=fixture(p,'legacy')
    assert result['cycles']['looseRuns']==n
    assert result['cycles']['looseColumns']==(n+2)//3
    assert result['cycles']['cycles']==3+n
    assert sum(a[1]=='LOAD' for a in x['ops'])==3+n
    assert sum(a[1]=='PRESENT' for a in x['ops'])==3+n
    assert x['trips'][0]['placements']==before['trips'][0]['placements']
    if n==1:
        assert before==x and old==t
    else:
        with pytest.raises(ValueError,match='per-box'):
            box_verify.inspect(p,p['scenarios'][0],before,old)
        assert x['trips'][0]['exit']>before['trips'][0]['exit']
        assert x['orders'][1]['floorOut']>before['orders'][1]['floorOut']
    chain=[c for k,v in path.items() if k.startswith('X0002.') for c in v]
    assert [c['first'] for c in chain]==list(range(1,n+1))
    assert all(c['first']==c['last'] for c in chain)
    assert x['ops'][chain[-1]['opRows'][1]][4]==x['orders'][1]['floorOut']


def test_other_units_identical(fixture):
    p=examples.example()
    x,t=fixture(p)
    assert (x,t)==fixture(p,'legacy')
    assert box_verify.inspect(p,p['scenarios'][0],x,t)[0]['cycles']['looseRuns']==0


def test_bad_release_and_phantom_step(fixture):
    p=make(3); raw,t=fixture(p)
    _,_,_,trace=box_verify.inspect(p,p['scenarios'][0],raw,t)
    x=deepcopy(raw)
    x['orders'][1]['floorOut']=x['ops'][trace['X0002.1'][0]['opRows'][1]][4]
    with pytest.raises(ValueError):
        box_verify.inspect(p,p['scenarios'][0],x,t)
    bad=deepcopy(raw)
    bad['ops'][trace['X0002.1'][1]['opRows'][2]][4]-=1
    with pytest.raises(ValueError,match='per-box'):
        box_verify.cycle_map(p['tickets'],bad,p['vehicle'])
    bad=deepcopy(p['tickets'])
    bad[1]['units'][0]['mm'][2]+=1
    with pytest.raises(ValueError,match='geometry'):
        box_verify.cycle_map(bad,raw,p['vehicle'])


def test_piece_ledger():
    assert [box_cycles.apportion(11,3,i,i) for i in (1,2,3)]==[4,4,3]
    assert box_cycles.apportion(11,3,2,3)==7
    with pytest.raises(ValueError):
        box_cycles.apportion(1,3,1,5)
