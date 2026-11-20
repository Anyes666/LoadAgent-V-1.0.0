"""Read-only single-vehicle projection of frozen inputs and saved algorithm geometry."""
import hashlib,json,math
from datetime import datetime
from urllib.parse import urlparse,parse_qs
from warehouse_api import context
from dispatch_read import result_available
from experiment_loading import is_experiment, recorded_trip_view, vehicle_sources, trip_detail
from dispatch_loading_units import totals as loading_unit_totals

PRODUCER='src/loadagent/domain/packing/block_space_packing.py'
KNOWN_PRODUCERS={'2bce9b56eba975fdfb7b201e61b92088ea3b3c2205a4837599f0b12ced34f56f'}
AXES=('x','y','z');DIMS=('dim_x','dim_y','dim_z')
ORIENTATIONS=['长×宽×高','宽×长×高','长×高×宽','高×长×宽','宽×高×长','高×宽×长']
def number(v,positive=False):
    return isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) and (v>0 if positive else True)
def dimensions(raw):
    ds=[raw.get(k) for k in ('车厢内长米','车厢内宽米','车厢内高米')]
    return ds if all(number(v,True) for v in ds) else None
def totals(items,field):
    values=[p[field] for p in items]
    return sum(values) if all(v is not None for v in values) else None

class LoadingService:
    def __init__(self,store,wstore):self.store=store;self.wstore=wstore
    def scope(self,dataset,key,*,include_trashed=False):
        if not key or (not key.startswith('RUN-') and key!='PREVIEW-'+dataset):raise ValueError('运行与数据集不匹配')
        plan,runs,sha=context(self.store,dataset,key if key.startswith('RUN-') else None,include_trashed=include_trashed)
        binding=next((r for r in runs if r['id']==key),{})
        m=self.wstore.get(key) if result_available(self.store,key,binding=binding) else None
        if m and (m['dataset_id']!=dataset or m['input_sha']!=sha):raise ValueError('运行模型与输入快照不匹配')
        return plan,runs,recorded_trip_view(m)
    def overview(self,dataset,key):
        p,runs,m=self.scope(dataset,key)
        return dict(dataset_id=dataset,key=key,filename=p['filename'],source_label=p['source_label'],source_kind=p['source_kind'],runs=runs,strategy=(m or {}).get('business',{}).get('strategy'),cursor=(m or {}).get('cursor'),vehicles=[dict(id=v['id'],type=v['type'],lane=v['lane']) for v in vehicle_sources(p,m)],has_result=bool(m and m['business']['status']=='COMPUTED'))
    def vehicle(self,dataset,key,vehicle_id):
        plan,_,m=self.scope(dataset,key)
        src=next((v for v in vehicle_sources(plan,m) if v['id']==vehicle_id),None)
        if not src:raise ValueError('当前运行中没有该车辆')
        return self.project_vehicle(dataset,key,src,plan,m)

    def project_vehicle(self,dataset,key,src,plan,m):
        if is_experiment(m) or (m or {}).get('scope')=='SOCIAL_SEVEN_V11':return trip_detail(dataset,key,src,plan,m)
        vehicle_id=src['id']
        b=(m or {}).get('business',{});v=next((v for v in (m or {}).get('vehicles',[]) if v['id']==vehicle_id),{})
        dims=dimensions(src['raw']);cargo={c['id']:c for c in plan['cargo']};rows=[];issues=[]
        loads=sorted(v.get('loads',[]),key=lambda x:x.get('load_seq') if type(x.get('load_seq')) is int else 0);ids=set();seqs=set()
        known=b.get('source_hashes',{}).get(PRODUCER) in KNOWN_PRODUCERS or bool(b.get('loading_unit_contract')=='loading-unit-plan-v2' and b.get('coordinate_contract')=='cm-min-corner-x-length-y-width-z-height-v1' and b.get('source_hashes',{}).get(PRODUCER)==b.get('execution_path',{}).get('identity',{}).get('source_hashes',{}).get(PRODUCER) and b.get('execution_path',{}).get('calls',{}).get('INVENTORY_GEOMETRY'))
        if loads and not known:issues.append('当前结果的坐标生产契约尚未核验')
        if not dims:issues.append('车厢内部尺寸未提供')
        originals={(p.get('physical_id'),p.get('ref')):p for p in b.get('placements',[])}
        for load in loads:
            p=load.get('placement') or {};c=cargo.get(load.get('cargo_id'));pid=load.get('physical_id');seq=load.get('load_seq');ref=load.get('placement_ref')
            if not c:raise ValueError('装载记录货物不属于当前输入快照')
            if pid in ids or seq in seqs or not isinstance(seq,int) or seq<1:issues.append('物理件或装载顺序重复/无效')
            ids.add(pid);seqs.add(seq)
            if sum(l.get('physical_id')==pid for other in (m or {}).get('vehicles',[]) for l in other.get('loads',[]))!=1:issues.append('物理件被多个车辆装载记录重复引用')
            original=originals.get((pid,ref));group=[r for g in b.get('geometry_versions',{}).get(ref,[]) for r in g.get('result_records',[])]
            raw_keys=('cargo_id','vehicle_id',*AXES,*DIMS,'orientation','load_seq')
            verified=bool(original and original==p and p.get('record_id')==c['id'] and p.get('physical_id')==pid and p.get('load_seq')==seq and any(all(r.get(k)==p.get(k) for k in raw_keys) for r in group))
            # calendar_operations uses lane/source_vehicle_id, distinct from geometry's SPEC ID.
            ledger_vehicle=src['lane']+'/'+vehicle_id
            action=next((a for a in b.get('actions',[]) if a.get('kind')=='CARGO_LOADED' and a.get('cargo_id')==pid and a.get('sequence')==load.get('source_sequence') and a.get('vehicle_id')==ledger_vehicle and a.get('load_seq')==seq),None)
            if not verified or not action:issues.append('装载位置的原始引用或车辆关联不完整')
            geometry=known and all(number(p.get(k)) for k in AXES) and all(number(p.get(k),True) for k in DIMS)
            orientation=p.get('orientation');geometry=geometry and type(orientation) is int and 0<=orientation<6
            if not geometry:issues.append('货物空间坐标、尺寸或朝向未提供或无效')
            position=[p[a]/100 for a in AXES] if geometry else None;size=[p[d]/100 for d in DIMS] if geometry else None
            if geometry and dims and any(x < -1e-6 or x+d>bound+1e-6 for x,d,bound in zip(position,size,dims)):issues.append('货物位置超出输入车厢边界')
            raw=c['raw'];unit_weight=raw.get('单件重量千克');unit_weight=unit_weight if number(unit_weight,True) else None
            unit_dims=[raw.get(k) for k in ('长度米','宽度米','高度米')];unit_volume=math.prod(unit_dims) if all(number(n,True) for n in unit_dims) else None
            if geometry and unit_volume is not None:
                perms=((0,1,2),(1,0,2),(0,2,1),(2,0,1),(1,2,0),(2,1,0))
                if any(abs(size[i]-unit_dims[j])>1e-6 for i,j in enumerate(perms[orientation])):issues.append('放置尺寸与输入单件尺寸/朝向不一致')
            end=start=None
            if action:
                try:
                    end=datetime.fromisoformat(action['at']).timestamp();start=datetime.fromisoformat(action['started_at']).timestamp()
                    if end!=load.get('end') or start!=load.get('start'):issues.append('逐件时间与原装车事件不一致')
                except (KeyError,ValueError,TypeError):end=start=None
            event=next((e for e in (m or {}).get('events',[]) if e['kind']=='LOAD' and e.get('vehicle_id')==vehicle_id and e.get('load_seq')==seq and e.get('cargo_id')==c['id']),None)
            zone=next((c0.get('zone',0) for c0 in (m or {}).get('cargo',[]) if c0['id']==c['id']),0)
            target=dict(dataset_id=dataset,key=key,event_id=event['id'],event_time=event['at'],entity_type='cargo',entity_id=c['id'],zone=zone,source_type='PLANNED_LOADING_REPLAY') if event else None
            identity='POS-'+hashlib.sha256(json.dumps([dataset,key,vehicle_id,pid,ref],ensure_ascii=False).encode()).hexdigest()[:12]
            rows.append(dict(loading_unit=c.get('loading_unit'),id=identity,id_basis='展示引用编号',physical_id=pid,cargo_id=c['id'],order_id=c.get('order'),waybill=c.get('waybill'),destination=c.get('province'),lane=c['lane'],quantity=c.get('quantity'),record_weight=c.get('weight'),record_volume=c.get('volume'),weight=unit_weight,volume=unit_volume,source_dimensions=unit_dims,dimension_source=c.get('dimension_source'),load_seq=seq,position_m=position,size_m=size,scene_center_m=[position[0]+size[0]/2,position[2]+size[2]/2,position[1]+size[1]/2] if geometry else None,scene_size_m=[size[0],size[2],size[1]] if geometry else None,orientation=ORIENTATIONS[orientation] if geometry else None,start=start,end=end,placement_ref=ref,source_vehicle_id=p.get('vehicle_id'),target=target))
        if seqs and seqs!=set(range(1,len(rows)+1)):issues.append('装载顺序不连续，保留原序号')
        if not issues:
            for i,p in enumerate(rows):
                for q in rows[i+1:]:
                    if all(min(x+d,y+e)-max(x,y)>1e-6 for x,d,y,e in zip(p['position_m'],p['size_m'],q['position_m'],q['size_m'])):issues.append('原装载位置存在箱体重叠')
        issues=list(dict.fromkeys(issues));spatial=bool(rows and not issues)
        cursor=(m or {}).get('cursor');done=[p for p in rows if p['end'] is not None and cursor is not None and p['end']<=cursor]
        capacity={k:src.get(k) if number(src.get(k),True) else None for k in ('weight','volume')}
        geometry=math.prod(dims) if dims else None
        effective=min(capacity['volume'],geometry) if capacity['volume'] is not None and geometry is not None else None
        return dict(schema='showcase-vehicle-loading-v1',dataset_id=dataset,key=key,vehicle_id=vehicle_id,strategy=b.get('strategy'),source_label=plan['source_label'],mode='spatial' if spatial else 'sequence' if rows else 'empty',issues=issues,coordinate_contract='厘米最小角 / X=0后门 / X长Y宽Z高' if known else None,vehicle=dict(id=vehicle_id,type=src.get('type'),lane=src.get('lane'),inner_m=dims,outer_length_m=None,max_weight=capacity['weight'],max_volume=capacity['volume'],declared_max_volume=capacity['volume'],geometry_volume=geometry,effective_volume=effective,arrival=src.get('arrival'),load_start=v.get('load_start'),loaded_at=v.get('loaded_at'),departure=v.get('departure')),cursor=cursor,placements=rows,statistics=dict(records=len({p['cargo_id'] for p in rows}),orders=len({p['order_id'] for p in rows}),placements=len(rows),planned_units=len(rows),completed_simulation_units=len(done),weight=totals(rows,'weight'),volume=totals(rows,'volume'),**({'loading_unit_totals':loading_unit_totals(plan,{p['cargo_id'] for p in rows}),'manual_seconds':sum(t['end']-t['start'] for t in b.get('manual_execution',{}).get('tasks',[]) if t['vehicle_id']==vehicle_id)} if plan.get('contract')=='loading-unit-plan-v2' else {}),dimension_source='模拟尺寸计算结果' if any(p['dimension_source']=='synthetic' for p in rows) else '输入尺寸计算结果'))
    def route(self,path):
        u=urlparse(path);q=parse_qs(u.query);dataset=q['dataset_id'][0];key=q['key'][0]
        if u.path=='/api/loading/context':return self.overview(dataset,key)
        if u.path=='/api/loading/vehicle':return self.vehicle(dataset,key,q['vehicle_id'][0])
        raise ValueError('单车查询接口不存在')
