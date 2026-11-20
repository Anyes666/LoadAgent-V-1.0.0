"""Execute owning CAL services in a write-confined child process."""
import sys,os,json,hashlib,ast
from pathlib import Path
sys.stdin.reconfigure(encoding='utf-8');sys.stdout.reconfigure(encoding='utf-8');sys.stderr.reconfigure(encoding='utf-8')
source=Path(sys.argv[1]).resolve();mode=sys.argv[2]
sys.path.insert(0,str(source));sys.dont_write_bytecode=True
if mode in ('run','guardcheck'):
    output=Path(sys.argv[3]).resolve();output.mkdir(parents=True,exist_ok=True)
    os.environ.update(TEMP=str(output),TMP=str(output),LOADAGENT_OUTPUT_ROOT=str(output/'exports'),MPLCONFIGDIR=str(output/'matplotlib'))
    os.chdir(output)
    def permitted(p):
        if isinstance(p,int) or p is None:return
        original=repr(p)
        p=os.fsdecode(p)
        if str(p).startswith('file:'):
            from urllib.parse import urlparse,unquote
            from urllib.request import url2pathname
            p=url2pathname(unquote(urlparse(str(p)).path))
        p=Path(os.fsdecode(p)).resolve()
        if p!=output and output not in p.parents:raise PermissionError('Adapter禁止写入隔离根之外：'+str(p)+' input='+original)
    def audit(name,args):
        if name=='open':
            mode=args[1];flags=args[2]
            if (isinstance(mode,str) and any(c in mode for c in 'wax+')) or (isinstance(flags,int) and flags & (os.O_WRONLY|os.O_RDWR|os.O_CREAT|os.O_TRUNC)):permitted(args[0])
        elif name in ('os.mkdir','os.remove','os.rmdir','os.chmod'):permitted(args[0])
        elif name in ('os.rename','os.replace'):permitted(args[0]);permitted(args[1])
        elif name=='sqlite3.connect' and args[0]!=':memory:':permitted(args[0])
        elif name in ('subprocess.Popen','os.system'):raise PermissionError('Adapter不启动外部命令')
        elif name=='socket.connect':raise PermissionError('Adapter只调用本地业务服务，不建立网络连接')
    sys.addaudithook(audit)
    if mode=='guardcheck':
        try:
            with open(source/'UI02_WRITE_GUARD_PROBE.tmp','w') as stream:stream.write('unexpected')
        except PermissionError:
            print(json.dumps({'outside_write_blocked':True}));sys.exit(0)
        raise RuntimeError('write guard failed')
if mode=='validate-cost':
    from cost_input import native_contract_issues
    request=json.load(sys.stdin)
    print(json.dumps({'issues':native_contract_issues(request['plan'],request['cost'])},ensure_ascii=False))
    sys.exit()
from src.loadagent.application.realtime.calendar_plan import LANES,TYPES
from src.loadagent.application.simulation.precompute_driver import LIMITS, execute, validate_support

def configure_scale(request):
    generation=request.get('plan',{}).get('generation',{})
    from adapter import S1_LARGE_DEMO_SHA
    if (generation.get('input_sha256')==S1_LARGE_DEMO_SHA and
            generation.get('scale_profile')=='S1_MIXED_2000_V1'):
        LIMITS.update(orders=2000,physical_cargo_units=4000)
        if sys.argv[2]=='run':
            import time
            original_replace=os.replace
            def retry_replace(source,target,*args,**kwargs):
                for attempt in range(40):
                    try:
                        return original_replace(source,target,*args,**kwargs)
                    except PermissionError:
                        if attempt==39:
                            raise
                        time.sleep(.1)
            os.replace=retry_replace
files=['src/loadagent/application/realtime/calendar_runtime.py','src/loadagent/application/realtime/calendar_operations.py','src/loadagent/application/simulation/precompute_driver.py','src/loadagent/application/dispatch/interactive.py','src/loadagent/domain/packing/block_space_packing.py']
identity={p:hashlib.sha256((source/p).read_bytes()).hexdigest() for p in files}
# Strategy is discovered from the actual constructor call, not invented options.
tree=ast.parse((source/files[0]).read_text(encoding='utf-8-sig'))
strategies=sorted({k.value.value for n in ast.walk(tree) if isinstance(n,ast.Call) and getattr(n.func,'id','')=='InteractiveSession' for k in n.keywords if k.arg=='strategy' and isinstance(k.value,ast.Constant)})
if mode=='probe':print(json.dumps({'strategies':strategies,'lanes':sorted(LANES),'types':sorted(TYPES),'vehicle_limit':LIMITS['physical_vehicles'],'source_hashes':identity},ensure_ascii=False));sys.exit()
request=json.loads(sys.stdin.read())
configure_scale(request)
if mode=='validate':
    try:
        validate_support(request['plan'],request['start'],request['end'])
    except (ValueError, TypeError, KeyError, OverflowError) as e:
        print(json.dumps({'error':str(e)},ensure_ascii=False))
    else:
        print(json.dumps({'valid':True}))
    sys.exit()
from dispatch_trace import install
from dispatch_progress import solver_observer
calls=install('S1',on_progress=solver_observer(output))
trace=execute(request['plan'],output/'cal',start=request['start'],end=request['end'],run_id=request['run_id'])
sys.setprofile(None)
(output/'execution_path.json').write_text(json.dumps({'actual_strategy':'S1','calls':calls}),encoding='utf8')
(output/'trace.json').write_text(json.dumps(trace,ensure_ascii=False,default=str),encoding='utf8')
print(json.dumps({'trace':str(output/'trace.json'),'source_hashes':identity,'actual_strategy':'S1'},ensure_ascii=False))
