"""Deterministic upright handling-unit support and propagated top-load checks (cm/kg)."""
import math

FIELDS=('loading_unit_version','unit_id','packaging_profile','packaging_kind','profile_version','profile_hash','upright_only','max_top_kg','max_layers','support_mode','contents_fragile','max_gross_kg')

def metadata(obj):
 if obj.get('loading_unit_version')!='loading-unit-plan-v2':return {}
 result={k:obj[k] for k in FIELDS}
 for k in ('max_top_kg','max_gross_kg'):
  if type(result[k]) not in (int,float) or not math.isfinite(result[k]) or result[k]<0:raise ValueError('LOADING_UNIT_INVALID_'+k)
 if type(result['max_layers']) is not int or result['max_layers']<1 or result['upright_only'] is not True:raise ValueError('LOADING_UNIT_INVALID_ORIENTATION_OR_LAYERS')
 if result['support_mode'] not in ('NO_TOP','FULL_PLANE','FRAME_ALIGNED'):raise ValueError('LOADING_UNIT_INVALID_SUPPORT')
 return result

def violations(placements,cargo):
 """Full support graph, downward mass propagation, and stack depth for every base."""
 by_id={str(c['cargo_id']):c for c in cargo};ps=list(placements);errors=[];supports={};children={i:[] for i in range(len(ps))}
 def fail(code,i):errors.append({'code':code,'cargo_id':str(ps[i]['cargo_id'])})
 for i,p in enumerate(ps):
  c=by_id[str(p['cargo_id'])]
  if c.get('loading_unit_version')!='loading-unit-plan-v2':continue
  if abs(float(p['dim_z'])-float(c['height_cm']))>1e-4 or not ((abs(float(p['dim_x'])-float(c['length_cm']))<1e-4 and abs(float(p['dim_y'])-float(c['width_cm']))<1e-4) or (abs(float(p['dim_x'])-float(c['width_cm']))<1e-4 and abs(float(p['dim_y'])-float(c['length_cm']))<1e-4)):fail('UNIT_UPRIGHT_OR_SIZE',i)
  if float(c['weight_kg'])>float(c['max_gross_kg'])+1e-6:fail('UNIT_GROSS_OVERLOAD',i)
  if float(p['z'])<=1e-4:continue
  links=[]
  for j,b in enumerate(ps):
   if i==j or str(p.get('vehicle_id',''))!=str(b.get('vehicle_id','')) or abs(float(b['z'])+float(b['dim_z'])-float(p['z']))>1e-4:continue
   ox=max(0,min(float(p['x'])+float(p['dim_x']),float(b['x'])+float(b['dim_x']))-max(float(p['x']),float(b['x'])))
   oy=max(0,min(float(p['y'])+float(p['dim_y']),float(b['y'])+float(b['dim_y']))-max(float(p['y']),float(b['y'])))
   if ox*oy>1e-5:links.append((j,ox*oy))
  area=float(p['dim_x'])*float(p['dim_y'])
  if abs(sum(a for _,a in links)-area)>1e-3:fail('UNIT_FULL_SUPPORT',i)
  for j,a in links:
   b=ps[j];bc=by_id[str(b['cargo_id'])]
   if bc.get('support_mode')=='NO_TOP':fail('UNIT_NO_TOP',j)
   if c['support_mode']=='FRAME_ALIGNED' or bc.get('support_mode')=='FRAME_ALIGNED':
    if c.get('packaging_profile')!=bc.get('packaging_profile') or len(links)!=1 or any(abs(float(p[k])-float(b[k]))>1e-4 for k in ('x','y','dim_x','dim_y')):fail('UNIT_FRAME_ALIGNMENT',i)
   children[j].append(i)
  supports[i]=links
 loads={i:0. for i in range(len(ps))};depth={i:1 for i in range(len(ps))}
 for i in sorted(range(len(ps)),key=lambda j:float(ps[j]['z']),reverse=True):
  c=by_id[str(ps[i]['cargo_id'])]
  if c.get('loading_unit_version')=='loading-unit-plan-v2':
   if loads[i]>float(c['max_top_kg'])+1e-6:fail('UNIT_TOP_OVERLOAD',i)
   if depth[i]>int(c['max_layers']):fail('UNIT_LAYER_LIMIT',i)
  area=sum(a for _,a in supports.get(i,[]))
  for j,a in supports.get(i,[]):
   loads[j]+=(float(c['weight_kg'])+loads[i])*a/area;depth[j]=max(depth[j],depth[i]+1)
 return errors
