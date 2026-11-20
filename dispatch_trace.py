"""Small execution-path attestation; counts entry calls, never changes decisions."""
import sys

def install(expected, on_progress=None):
    counts={}
    modules={}
    entries={
        ('optimizer.py','optimize'):'COST_V2_OPTIMIZE',
        ('calendar_runtime.py','_new_session'):'S1_SESSION',
        ('dispatch_engine.py','propose_candidates'):'S1_CANDIDATES',
        ('cost_arrangements.py','build_arrangements'):'COST_ARRANGEMENTS',
        ('inventory.py','verify_manifest'):'INVENTORY_GEOMETRY',
    }
    def profile(frame,event,arg):
        if event=='return' and frame.f_code.co_name=='verify_manifest' and frame.f_code.co_filename.replace('\\','/').endswith('/application/inventory.py'):
            local=frame.f_locals;result=local.get('result') or {}
            if any(c.get('loading_unit_version')=='loading-unit-plan-v2' for c in local.get('rows',[])):
                proofs=counts.setdefault('geometry_results',[])
                if len(proofs)<128:
                    unplaced=result.get('unplaced_df')
                    proofs.append({'status':result.get('status'),'unplaced':[{str(k):str(local.get('cargo_alias',{}).get(str(v),v)) if k=='cargo_id' else str(v) for k,v in r.items()} for r in unplaced.to_dict('records')] if unplaced is not None else [],'unit_errors':local.get('unit_errors',[])})
            return
        if event!='call' or frame.f_code.co_name not in {'_new_session','propose_candidates','build_arrangements','verify_manifest','optimize'}:return
        name=frame.f_code.co_filename.replace('\\','/').rsplit('/',1)[-1]
        key=entries.get((name,frame.f_code.co_name))
        if key:
            counts[key]=counts.get(key,0)+1
            if key=='INVENTORY_GEOMETRY':
                inputs=counts.setdefault('geometry_inputs',[])
                cargo=frame.f_locals.get('manifest',{}).get('cargo',[])
                if len(inputs)<128 and any(c.get('loading_unit_version')=='loading-unit-plan-v2' for c in cargo):
                    inputs.append([{k:v for k,v in c.items() if k not in ('trace','parents')} for c in cargo])
            modules[key]=frame.f_code.co_filename
            counts['module_paths']=modules
            if ((expected=='S1' and key.startswith('COST_')) or
                (expected in ('COST_NATIVE','COST_V2') and key.startswith('S1_')) or
                (expected=='COST_V2' and key=='COST_ARRANGEMENTS') or
                (expected=='COST_NATIVE' and key=='COST_V2_OPTIMIZE')):
                raise RuntimeError('实际调用路径与策略身份不一致：'+key)
            if on_progress:on_progress(dict(counts))
    sys.setprofile(profile)
    return counts
