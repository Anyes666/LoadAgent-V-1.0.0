"""COST subprocess boundary. All writes are confined to one Run directory."""
import sys, os, json, hashlib
from pathlib import Path

def guard(output):
    def permitted(value):
        if value is None or isinstance(value, int): return
        value = os.fsdecode(value)
        if value.startswith('file:'):
            from urllib.parse import urlparse, unquote
            from urllib.request import url2pathname
            value = url2pathname(unquote(urlparse(value).path))
        p = Path(value).resolve()
        if p != output and output not in p.parents: raise PermissionError('运行写入超出独立目录：'+str(p))
    def audit(event, args):
        if event == 'open':
            mode, flags = args[1], args[2]
            if isinstance(mode,str) and any(c in mode for c in 'wax+') or isinstance(flags,int) and flags & (os.O_WRONLY|os.O_RDWR|os.O_CREAT|os.O_TRUNC): permitted(args[0])
        elif event in ('os.mkdir','os.remove','os.rmdir','os.chmod'): permitted(args[0])
        elif event in ('os.rename','os.replace'): permitted(args[0]); permitted(args[1])
        elif event == 'sqlite3.connect' and args[0] != ':memory:': permitted(args[0])
        elif event in ('subprocess.Popen','os.system','socket.connect'): raise PermissionError('运行worker禁止外部命令及网络连接')
    sys.addaudithook(audit)

if __name__ == '__main__':
    sys.stdin.reconfigure(encoding='utf-8'); sys.stdout.reconfigure(encoding='utf-8'); sys.stderr.reconfigure(encoding='utf-8')
    source, output = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    output.mkdir(parents=True,exist_ok=True)
    os.environ.update(TEMP=str(output),TMP=str(output),LOADAGENT_OUTPUT_ROOT=str(output/'exports'),MPLCONFIGDIR=str(output/'matplotlib'),LOADAGENT_SOURCE_ROOT=str(source))
    sys.path.insert(0,str(source)); sys.dont_write_bytecode=True; os.chdir(output); guard(output)
    from cost_runner import run
    try:
        from dispatch_config import preflight
        from dispatch_safety import validate_result
        from cost_input import native_contract_issues
        payload = json.load(sys.stdin)
        strategy=payload.get('identity', {'strategy_id': 'COST_NATIVE'})['strategy_id']
        check = preflight(payload['plan'], strategy, payload['config'], native_cost_check=native_contract_issues)
        if not check['available']:
            raise ValueError('；'.join(i['message'] for i in check['issues']))
        if 'identity' in payload and payload['identity'] != check['identity']:
            raise ValueError('COST Worker策略版本与冻结身份不一致')
        from dispatch_trace import install
        from dispatch_progress import solver_observer
        calls=install(strategy,on_progress=solver_observer(output))
        if strategy=='COST_V2':
            from workbench.cost_v2.adapter import run as run_v2
            from src.loadagent.application.dispatch.cost_v2.optimizer import optimize
            def advisor(snapshot,request,**services):
                return optimize(snapshot,request,beam_width=4,**services)
            result=run_v2(payload,output,source,cost_advisor=advisor)
            if not calls.get('COST_V2_OPTIMIZE') or calls.get('COST_ARRANGEMENTS'):
                raise ValueError('COST_V2 execution path was not verified')
        else:
            result=run(payload,output,source)
        sys.setprofile(None)
        _, all_departed = validate_result(payload['plan'], strategy, result)
        result['complete'] = result['native_status']=='COMPLETE' and all_departed
        result['execution_path']={'actual_strategy':strategy,'calls':calls,'source_root':str(source),'identity':check['identity']}
        (output/'result.json').write_text(json.dumps(result,ensure_ascii=False,allow_nan=False,default=str),encoding='utf8')
        print(json.dumps({'result':str(output/'result.json')}))
    except Exception as e:
        import traceback
        traceback.print_exc()
        print(json.dumps({'error':str(e)})); sys.exit(1)
