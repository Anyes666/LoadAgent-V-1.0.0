"""One-time, pre-simulation seal of the scientific design, charge tests and validation code."""
import hashlib
from shutil import copyfile
import sys
from .native import FILES,compile_source
from .archive import (ROOT,HERE,PLAN,WH,OPS,STUDY,RECEIPT,DESIGN,REV,read,dump,
                      digest,check,parent,attest,now)


def main(name,log):
    root,v,m=parent(name,'inputs')
    record=attest(name)
    inp=STUDY/'inputs'
    check(not (inp/'frozen.json').exists() and not (inp/'design.json').exists(),'protocol exists')
    test=RECEIPT/'check'/log
    check('passed' in test.read_text(encoding='utf8').splitlines()[-1] and 'failed' not in test.read_text(encoding='utf8'),
          'test record')
    src={HERE/f if isinstance(f,str) else f for f in FILES}
    src.update(HERE.glob('*.py'))
    src.update(ROOT.glob('tests/test_linyi_service_*.py'))
    src.update({WH/'Fixture.java.txt',WH/'scenario.json',OPS/'intake_audit.py',PLAN,HERE/'design.json',HERE/'contract.md'})
    contract=read(STUDY/'run_contract.json')
    contract.update(status='FROZEN',
       hypothesis='检验普通干货复核假设及同一目的点跨货源合并能否支持在全部入样中的联合通过。容许全为零。',
       changed_variable='按九情景表，RETURN→BRIDGE多项共同变动，其余仅按各自对照项解释。',
       datasets=[dict(source='F11 2026-04-01',rows=1399,unresolved=817,sha256=m['data_hash']['sem_f11']),
          dict(source='F09、F10 历史车次，含截止前有价27批；F01至F07同名件均参考取冻结加工结果',manifest=record['sha256'])],
       data_split_policy='同一日固定流程复核，未训练未留出。F09、F10全表的部门文字匹配只用于事后构造A、B池，与事实货权无关。',
       metrics=dict(primary='CHECK 中含净运费口径、A营混合车、7300元、整车全部票扫描后48h内、名义投影、经营双条件共同通过票数/1399',
         secondary=['逐票和逐车时效、覆盖及等候','装具件数、皮重和场地','双方人时、可结算区间、车费上界','收入和共同运价必要条件']),
       hard_gates=['企业工作簿哈希与逐行复核','RETURN 完整结果和事件相等','无丢票及非法放行','名义外廓及收入与费用守恒','原生时钟及设备时序'],
       seed_policy='上游估计时刻固定101。模型无新增随机抽样。',repetitions=1,hardware={'cpu_count':m['environment']['cpu_count']},
       environment=m['environment'],commands=[m['command'],'python -B -m pytest -q -p no:cacheprovider tests/test_linyi_service_*.py',
       'python -B -X utf8 -m experiments.linyi_service.native A <protocol sha256>',
       'python -B -X utf8 -m experiments.linyi_service.native B <protocol sha256>'],
       failure_statuses=['FAILED','NO_GO','PARTIAL'],
       notes=['900秒仅限原生仿真，每组360秒超时。失败只作故障复验。',
              '合成工位测试、资料复读、账后计算、独立校验与文档另记。未实测数据不作为企业经营结论。'])
    for file in (PLAN,HERE/'design.json',HERE/'contract.md',test):
        copyfile(file,inp/file.name)
    dump(inp/'protocol.json',contract)
    files={f.relative_to(ROOT).as_posix():digest(f) for f in sorted(src)}
    value=dict(version=REV,inputs=name,inputManifest=record['sha256'],payload=m['private_hashes']['inputs.json'],
        design=m['design'],contract=m['protocol'],protocol=digest(inp/'protocol.json'),preflight=digest(test),
        frozen=now().isoformat(),hub=hashlib.sha256(compile_source().encode()).hexdigest(),sources=files)
    dump(inp/'frozen.json',value)
    print(name,'sealed',len(files),'sources',digest(inp/'frozen.json'))


if __name__=='__main__':
    main(*sys.argv[1:])
