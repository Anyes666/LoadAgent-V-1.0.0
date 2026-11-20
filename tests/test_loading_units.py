from copy import deepcopy
from io import BytesIO
import importlib.util
from pathlib import Path
import pytest
from openpyxl import load_workbook
from backend import parse,template,Store
from dispatch_loading_units import PROFILES,VERSION,totals,contract_issues
from workbench.cost_v2.site import build_site_config
from dispatch_config import preflight
from cost_input import cost_geometry
from cost_equipment import schedule,EquipmentConflict

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('unit_rules',ROOT/'v2-native/src/loadagent/domain/packing/loading_units.py');rules=importlib.util.module_from_spec(spec);spec.loader.exec_module(rules)

def plan():return parse(template('COST_V2',VERSION),'units.xlsx')
def edit(field,value,row=2):
 wb=load_workbook(BytesIO(template('COST_V2',VERSION)));ws=wb['货物到场计划'];headers=[c.value for c in ws[1]];ws.cell(row,headers.index(field)+1,value);out=BytesIO();wb.save(out);return parse(out.getvalue(),'edited.xlsx')

def test_template_multiline_identity_and_money(tmp_path):
 p=plan();assert p['can_run'] and not p['issues'];assert p['source_kind']=='USER_IMPORT'
 assert len(p['cargo'])==12 and len({c['order'] for c in p['cargo']})==6
 assert {c['loading_unit']['profile']['id'] for c in p['cargo']}==set(PROFILES)
 assert totals(p)['order_income_yuan']==36000 and totals(p)['inner_pieces']==78
 assert not contract_issues(p)
 store=Store(tmp_path/'s.sqlite3');saved=store.save(p,b'controlled')
 with store.db() as db:
  import json
  assert len(json.loads(db.execute('SELECT payload FROM imported_order LIMIT 1').fetchone()[0])['cargo'])==2
 assert store.get(saved['dataset_id'])['packaging_snapshot']==p['packaging_snapshot']

@pytest.mark.parametrize('field,value', [('包装规格','BAD'),('内部件数',1.5),('净重千克',float('inf')),('净重千克',990),('截止时间','2026-11-13T07:00:00+08:00'),('重量来源',''),('装载单元ID','UNIT-002'),('净重千克','=1+2')])
def test_bad_workbook_is_not_runnable(field,value):
 p=edit(field,value);assert not p['can_run']

def test_source_and_confirmation_and_other_strategy_compatibility():
 p=edit('净重千克',210);assert p['can_run'];cfg=build_site_config(p,'LOADING-UNITS-V2-SIM')
 assert preflight(p,'COST_V2',cfg)['available']
 for sid in ('S1','COST_NATIVE'):assert 'LOADING_UNIT_STRATEGY' in [i['code'] for i in preflight(p,sid,cfg)['issues']]
 cfg['cost']['loading_unit_assumptions_confirmed']=False;assert not preflight(p,'COST_V2',cfg)['available']
 p['cargo'][0]['raw']['长度米']=20;assert contract_issues(p)

def stack(kind='CAGE-STD',mass=400,count=3):
 p=next(c for c in plan()['cargo'] if c['loading_unit']['profile']['id']==kind);g=cost_geometry(p);cargo=[];placements=[]
 for i in range(count):
  cid='U'+str(i);cargo.append({**g,'cargo_id':cid,'weight_kg':mass});placements.append(dict(cargo_id=cid,vehicle_id='V',x=0,y=0,z=i*g['height_cm'],dim_x=g['length_cm'],dim_y=g['width_cm'],dim_z=g['height_cm']))
 return cargo,placements

def test_support_propagation_alignment_and_layers():
 cargo,ps=stack();assert not rules.violations(ps,cargo)
 cargo[2]['weight_kg']=700;assert 'UNIT_TOP_OVERLOAD' in {e['code'] for e in rules.violations(ps,cargo)}
 cargo,ps=stack();ps[1]['x']=1;assert 'UNIT_FRAME_ALIGNMENT' in {e['code'] for e in rules.violations(ps,cargo)}
 cargo,ps=stack('WRAP-STD',100,3);assert 'UNIT_LAYER_LIMIT' in {e['code'] for e in rules.violations(ps,cargo)}
 cargo,ps=stack('WRAP-STD',360,2);assert 'UNIT_TOP_OVERLOAD' in {e['code'] for e in rules.violations(ps,cargo)}
 cargo,ps=stack('PALLET-STD',100,2);assert 'UNIT_NO_TOP' in {e['code'] for e in rules.violations(ps,cargo)}
 cargo,ps=stack('WRAP-STD',100,2);ps[1]['x']=2;assert 'UNIT_FULL_SUPPORT' in {e['code'] for e in rules.violations(ps,cargo)}
 ps[1]['dim_z']=50;assert 'UNIT_UPRIGHT_OR_SIZE' in {e['code'] for e in rules.violations(ps,cargo)}

def test_manual_exclusion_clearance_cost_and_deadline():
 p=plan();cfg=build_site_config(p,'LOADING-UNITS-V2-SIM');cost=cfg['cost'];c=p['cargo'][0];uid=c['id']+'-U1';cost['orders'][c['order']]['ready_at']=cost['start_at']
 units={uid:{'cargo':c,'order_id':c['order'],'physical_id':'PH','size':([1,1.2,.9],210)}}
 trip={'vehicle':{'inner_width_cm':250},'vehicle_id':p['vehicles'][0]['id'],'start_at':cost['start_at'],'placements':[{'cargo_id':uid,'load_seq':1,'dim_x':100,'dim_y':120,'dim_z':90,'x':0,'y':0,'z':0}]}
 a=schedule(trip,units,{uid:[32,1.2,-18]},cost,cfg['warehouse'],float('-inf'),'D')
 review=a['manual_tasks'][0];returned=next(t for t in a['tasks'] if t['kind']=='LOADER_RETURN');assert review['start']>=returned['end'];assert a['manual_seconds']==70
 assert a['manual_tasks'][-1]['end']<a['departure'];assert a['manual_cost_cents']==117
 b=schedule(trip,units,{uid:[32,1.2,-18]},cost,cfg['warehouse'],float('-inf'),'E',dock=2,manual_bookings=[(review['start']-1000,review['end']+1000)])
 assert b['manual_tasks'][0]['start']>=review['end']+1000
 cost['orders'][c['order']]['deadline']=__import__('datetime').datetime.fromtimestamp(a['complete']+30,__import__('datetime').timezone(__import__('datetime').timedelta(hours=8))).isoformat()
 with pytest.raises(EquipmentConflict,match='EQUIPMENT_DEADLINE'):schedule(trip,units,{uid:[32,1.2,-18]},cost,cfg['warehouse'],float('-inf'),'F')
 units[uid]['size']=([1,1.2,.9],2001)
 with pytest.raises(EquipmentConflict,match='FORKLIFT_OVERWEIGHT'):schedule(trip,units,{uid:[32,1.2,-18]},cost,cfg['warehouse'],float('-inf'),'G')


def test_native_packer_uses_carrier_bearing_instead_of_legacy_heavy_floor(tmp_path):
 import subprocess,sys,json
 program="""
import sys,json,pandas as pd
sys.path.insert(0,sys.argv[1])
from src.loadagent.domain.packing.cargo_classifier import CargoClassifier
from src.loadagent.domain.packing.block_space_packing import _BlockSpacePacker,_row_to_item
from src.loadagent.domain.packing.loading_units import violations
base=json.loads(sys.stdin.read());answers=[]
for mass in (300,400):
 cargo=[{**base,'cargo_id':'U'+str(i),'order_id':'O','weight_kg':mass} for i in range(2)]
 classified=CargoClassifier().classify(pd.DataFrame(cargo));assert set(classified.cargo_class)=={'M'}
 packer=_BlockSpacePacker(100,120,240,12000)
 for row in classified.to_dict('records'):packer.place(_row_to_item(row),max_seq=1)
 answers.append({'mass':mass,'placed':len(packer.placed),'reason':packer.last_unplaced_reason,'max_z':max(p.z for p in packer.placed)})
frame={**base,'packaging_profile':'CAGE-STD','packaging_kind':'cage-pallet','support_mode':'FRAME_ALIGNED','max_layers':3,'max_top_kg':1000,'height_cm':117,'weight_kg':400}
packer=_BlockSpacePacker(100,120,360,12000)
for i in range(3):packer.place(_row_to_item({**frame,'cargo_id':'F'+str(i),'order_id':'O','cargo_class':'M'}),max_seq=1)
assert len(packer.placed)==3,(len(packer.placed),packer.last_unplaced_reason)
print(json.dumps(answers))
"""
 c=next(c for c in plan()['cargo'] if c['loading_unit']['profile']['id']=='WRAP-STD')
 g=cost_geometry(c);g['fragile']='no';g['can_stack']='yes';g['can_rotate']='yes'
 r=subprocess.run([sys.executable,'-B','-c',program,str(ROOT/'v2-native')],input=__import__('json').dumps(g),capture_output=True,text=True,timeout=30)
 assert r.returncode==0,r.stderr
 a,b=__import__('json').loads(r.stdout);assert a['placed']==2 and a['max_z']>0;assert b['placed']==1 and b['reason']=='UNIT_TOP_OVERLOAD'
