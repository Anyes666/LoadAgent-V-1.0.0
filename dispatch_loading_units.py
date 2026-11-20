"""Versioned packaged handling-unit workbook and simulation assumptions."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO
import json, math
from openpyxl import Workbook

VERSION='loading-unit-plan-v2'
PROFILE_ID='LOADING-UNITS-V2-SIM'
HEADERS=['订单号','装载单元ID','货物品类','包装规格','内部件数','净重千克','重量来源','专线','目的地','到场时间','截止时间','卸货顺序','内部货物易碎','整票收入元']
SPEC_HEADERS=['规格ID','版本','类型','宽度米','长度米','高度米','载具皮重千克','包材重量千克','单元毛重上限千克','顶部附加质量上限千克','最多层数','支撑条件']
PROFILES={}
for kind,variants,tare,pack,gross,top,layers,support in [
 ('standard-pallet',[('PALLET-STD',1.2,1,.9),('PALLET-LONG',.8,1.4,1.05)],25,5,1000,0,1,'NO_TOP'),
 ('cage-pallet',[('CAGE-STD',1.2,1,1.17),('CAGE-SMALL',1,.8,1)],60,0,800,1000,3,'FRAME_ALIGNED'),
 ('wrapped-pallet',[('WRAP-STD',1.2,1,1.2),('WRAP-TALL',.8,1.6,1.5)],25,3,1000,350,2,'FULL_PLANE')]:
 for code,w,l,h in variants:
  PROFILES[code]=dict(id=code,version=1,kind=kind,width_m=w,length_m=l,height_m=h,tare_kg=tare,packaging_kg=pack,max_gross_kg=gross,max_top_kg=top,max_layers=layers,support=support)

def profile_hash():
 return sha256(json.dumps(PROFILES,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def spec_rows():
 return [[p[k] for k in ('id','version','kind','width_m','length_m','height_m','tare_kg','packaging_kg','max_gross_kg','max_top_kg','max_layers','support')] for p in PROFILES.values()]

def template():
 from backend import VEHICLE_HEADERS
 wb=Workbook(); ws=wb.active;ws.title='货物到场计划';ws.append(HEADERS)
 start=datetime(2026,11,13,8,tzinfo=timezone(timedelta(hours=8)))
 codes=list(PROFILES)
 # Two units per profile, two DIFFERENT profiles per order.
 for n in range(12):
  oid=n//2+1;code=codes[n%6]
  ws.append([f'ORDER-{oid:02}',f'UNIT-{n+1:03}','日用品',code,5+n%4,180+n*5,'仿真假设','SIM-L1','模拟目的地A',start.isoformat(),(start+timedelta(hours=6)).isoformat(),1,'否',6000 if n%2==0 else None])
 specs=wb.create_sheet('包装规格');specs.append(SPEC_HEADERS)
 for row in spec_rows():specs.append(row)
 vs=wb.create_sheet('车辆到场计划');vs.append(VEHICLE_HEADERS)
 for n in range(3):vs.append([f'SIM-TRUCK-{n+1}','仿真厢式车','SIM-L1',start.isoformat(),12000,54,9,2.5,2.4])
 notes=wb.create_sheet('填写说明')
 for line in [VERSION,'一行一个不可拆分装载单元；同订单全部单元整单同车。内部件数仅用于内容统计。','包装规格为版本化仿真假设，宽×长×高；净重+皮重+包材=单元毛重。','顶部载荷指上方所有单元传递的累计毛重；层数含底层；正立且允许水平90度旋转。','每单整票收入填写一次；多行重复填写须相同，汇总只计一次。','在运行向导明确确认仿真规格和仿真费用；编辑后按契约校验。','一名共享辅助员：设备清场后每单元10秒复核，每车60秒固定；叉车上限2000kg。','包装规格表须保持与版本匹配；实际业务重量由称重站采集，替换净重与重量来源。']:
  notes.append([line])
 for sheet in wb:
  sheet.freeze_panes='A2';sheet.auto_filter.ref=sheet.dimensions
  for column in sheet.columns:sheet.column_dimensions[column[0].column_letter].width=22
 notes.column_dimensions['A'].width=120
 out=BytesIO();wb.save(out);return out.getvalue()

def parse_workbook(data,filename,wb):
 from backend import parse,CARGO_HEADERS,VEHICLE_HEADERS,digest,source_info
 errors=[]
 def err(row,field,reason,obj=''):
  errors.append(dict(sheet='货物到场计划',row=row,object=obj,field=field,reason=reason,severity='错误'))
 try:
  if '填写说明' not in wb.sheetnames or wb['填写说明']['A1'].value!=VERSION:raise ValueError('填写说明A1须为 '+VERSION)
  if '包装规格' not in wb.sheetnames:raise ValueError('缺少包装规格表')
  actual=[list(row) for row in wb['包装规格'].values if any(v is not None for v in row)]
  if actual!=[SPEC_HEADERS,*spec_rows()]:raise ValueError('包装规格表与版本不符，请重新下载模板；规格尺寸及承压参数按版本维护')
  main=wb['货物到场计划'];rows=main.iter_rows();heads=[c.value for c in next(rows)]
  if len(heads)!=len(set(heads)) or any(h not in heads for h in HEADERS):raise ValueError('装载单元表头缺失或重复')
  legacy=Workbook();ws=legacy.active;ws.title='货物到场计划'
  extra=[h for h in HEADERS if h not in CARGO_HEADERS]+['易碎','允许堆叠','允许旋转','承压状态']
  ws.append(CARGO_HEADERS+extra);metadata={}
  for n,cells in enumerate(rows,2):
   if n>20001:raise ValueError('每表最多20000条')
   if all(c.value is None for c in cells):continue
   raw={h:c.value for h,c in zip(heads,cells)};uid=str(raw.get('装载单元ID') or '').strip();code=raw.get('包装规格');p=PROFILES.get(code)
   for h,c in zip(heads,cells):
    if c.data_type=='f':err(n,h,'公式单元格须提供明确值',uid)
   if not p:err(n,'包装规格','未知规格ID',uid);p=next(iter(PROFILES.values()))
   try:
    net=float(raw.get('净重千克'));count=float(raw.get('内部件数'))
    if not math.isfinite(net) or net<=0 or not math.isfinite(count) or count<=0 or not count.is_integer():raise ValueError()
   except (TypeError,ValueError):err(n,'净重千克/内部件数','净重须有限正数，内部件数须正整数',uid);net=1;count=1
   gross=net+p['tare_kg']+p['packaging_kg']
   if gross>p['max_gross_kg']:err(n,'净重千克',f'单元毛重 {gross:g} kg 超过规格上限 {p["max_gross_kg"]} kg',uid)
   if not str(raw.get('重量来源') or '').strip():err(n,'重量来源','缺失',uid)
   try:
    unload=float(raw.get('卸货顺序'));assert math.isfinite(unload) and unload>0 and unload.is_integer()
    arrival=datetime.fromisoformat(str(raw['到场时间']));deadline=datetime.fromisoformat(str(raw['截止时间']));assert arrival<deadline
   except (KeyError,ValueError,TypeError,AssertionError):err(n,'截止时间/卸货顺序','须有完整时间且截止晚于到场，卸货顺序须正整数',uid)
   from dispatch_inputs import explicit_flag
   try:fragile=explicit_flag(raw.get('内部货物易碎'),'内部货物易碎')
   except ValueError as e:err(n,'内部货物易碎',str(e),uid);fragile=False
   base=dict(zip(CARGO_HEADERS,[raw.get('订单号'),uid,'',raw.get('专线'),raw.get('目的地'),raw.get('到场时间'),1,gross,p['length_m'],p['width_m'],p['height_m'],'synthetic',raw.get('货物品类'),'打包单元正立；按规格承压',raw.get('整票收入元')]))
   base.update(raw);base.update({'易碎':False,'允许堆叠':p['max_layers']>1,'允许旋转':True,'承压状态':p['max_top_kg']>0})
   ws.append([base.get(k) for k in CARGO_HEADERS+extra])
   metadata[n]=dict(unit_id=uid,profile=deepcopy(p),profile_hash=profile_hash(),net_kg=net,gross_kg=gross,inner_count=int(count),contents_fragile=fragile,weight_source=raw.get('重量来源'))
  if '车辆到场计划' in wb.sheetnames:
   vs=legacy.create_sheet('车辆到场计划')
   for row in wb['车辆到场计划'].values:vs.append(list(row))
  out=BytesIO();legacy.save(out)
  result=parse(out.getvalue(),filename,_allow_multi=True)
  orders={}
  for row in result['cargo']:
   row['loading_unit']=metadata[row['row']];group=orders.setdefault(row['order'],[]);group.append(row)
  for oid,group in orders.items():
   if len({(r['lane'],r['province'],str(r['raw'].get('截止时间')),r['raw'].get('卸货顺序')) for r in group})!=1:err(group[0]['row'],'订单号','同单的专线、目的地、截止时间和卸货顺序须一致',oid)
   incomes={r['historical_freight_yuan'] for r in group if r['historical_freight_yuan'] is not None}
   if len(incomes)>1:err(group[0]['row'],'整票收入元','同单收入须一致，整票只计一次',oid)
  result.update(contract=VERSION,sha256=digest(data),**source_info(digest(data)),packaging_snapshot={'version':VERSION,'profiles':deepcopy(PROFILES),'sha256':profile_hash(),'mode':'SIMULATION'})
  priced={o for o,g in orders.items() if any(c['historical_freight_yuan'] is not None for c in g)}
  result['issues']=[i for i in result['issues'] if not (i['field']=='历史运费元' and any(c['row']==i['row'] and c['order'] in priced for c in result['cargo']))]
  result['issues'].extend(errors);result['can_run']=result['can_run'] and not errors
  return result
 finally:wb.close()

def totals(plan,cargo_ids=None):
 rows=[c for c in plan['cargo'] if cargo_ids is None or c['id'] in cargo_ids];units=[c['loading_unit'] for c in rows if c.get('loading_unit')]
 orders={c['order'] for c in rows};income={o:next((c.get('historical_freight_yuan') for c in rows if c['order']==o and c.get('historical_freight_yuan') is not None),None) for o in orders}
 return dict(orders=len(orders),loading_units=len(units),inner_pieces=sum(u['inner_count'] for u in units),net_kg=sum(u['net_kg'] for u in units),gross_kg=sum(u['gross_kg'] for u in units),occupied_volume_m3=sum(c.get('volume') or 0 for c in rows),order_income_yuan=sum(income.values()) if all(v is not None for v in income.values()) else None)


def contract_issues(plan):
 errors=[]
 if plan.get('contract')!=VERSION:return errors
 if plan.get('packaging_snapshot')!={'version':VERSION,'profiles':PROFILES,'sha256':profile_hash(),'mode':'SIMULATION'}:
  errors.append({'code':'UNIT_PROFILE_CHANGED','message':'规格快照与当前版本不符，请重新导入'})
 for c in plan['cargo']:
  try:
   u=c['loading_unit'];p=PROFILES[u['profile']['id']]
   assert u['unit_id']==c['id'] and u['profile']==p and u['profile_hash']==profile_hash() and c['quantity']==1
   assert math.isfinite(u['net_kg']) and u['net_kg']>0 and type(u['inner_count']) is int and u['inner_count']>0
   gross=u['net_kg']+p['tare_kg']+p['packaging_kg']
   assert abs(gross-u['gross_kg'])<1e-6 and abs(c['weight']-gross)<1e-6 and gross<=p['max_gross_kg']
   assert all(abs(c['raw'][k]-v)<1e-6 for k,v in [('单件重量千克',gross),('长度米',p['length_m']),('宽度米',p['width_m']),('高度米',p['height_m'])])
  except (KeyError,TypeError,ValueError,AssertionError):errors.append({'code':'UNIT_INPUT_CHANGED','message':f"装载单元 {c['id']} 的尺寸、净毛重或规格与版本不一致"})
 return errors
