"""Build the controlled user delivery from sealed models and ledgers."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
from .archive import (HERE, Run,ROOT,OLD,UI,DESIGN,check,read,dump,digest,parent,attest_run,canonical,
                      BUNDLE,walk)
from . import income,semantics,browser,export
from .native import identity,subset,LOCK
from experiments.linyi_warehouse import ple

MODELS={'A':'A_仓容与分流','B':'B_运输与复核'}


def sources(t,source):
    _,_,m=parent(source,'readback')
    p,ctl,rb=t.source(source,'readback',['index.json','app-data.json','diagnostics.json','remeasure.json'])
    items=read(ctl/'app-data.json')
    audit=read(p/'index.json')['audit']
    check(audit==attest_run(m['audit_run']) and items['audit']==audit['sha256'],'app lineage')
    ids=list(items['arms'])
    ap,av,am=t.source(m['audit_run'],'audit',['summaries.json','matched.json','receipt.json','checks.json','scope.json',
                                             'resources.json',*[k+'.json' for k in ids]])
    inp,ic,im=t.source(m['input_run'],'inputs',['payload.json','fees.json','field_ledger.json','signal_ledger.json',
                                               'reconciliation.json','signals.json','geometry.json','frames.json','bounds.json'])
    check(attest_run(m['input_run'])==items['receipt']['inputs'] and read(ap/'receipt.json')==items['receipt']
          and items['release'] is False and items['production'] is False and items['optimization'] is False,
          'assembly mismatch')
    for meta in (rb,am,im):
        check(all(digest(ROOT/f)==h for f,h in meta['source_hashes'].items()),'source drift '+meta['mode'])
    protocol=read(t.pin('pre-run',BUNDLE/'inputs/frozen.json',LOCK))
    check(protocol['pilot_inputs']==im['private_hashes']['payload.json'] and
          items['receipt']['gates']['dispatch']=='BLOCKED','freeze scope')
    data=read(ic/'payload.json')
    t.note('re-read enterprise fields and classifications in memory')
    old=read(ic/'fees.json')
    money,fields=income.audit(t.pin,data['tickets'],old)
    signs,tags=semantics.audit(t.pin,data['tickets'])
    check(canonical(money)==canonical(read(inp/'reconciliation.json')) and canonical(fields)==canonical(read(ic/'field_ledger.json'))
          and canonical(signs)==canonical(read(inp/'signals.json')) and canonical(tags)==canonical(read(ic/'signal_ledger.json')),
          'enterprise source drift')
    check(all(t.m['data_hash'][k]==im['data_hash'][k] for k in ['inc_F11','inc_F09','inc_F10','sem_f11']),'raw sources')
    ledgers={k:read(av/(k+'.json')) for k in ids}
    t.m.update(readback=source,audit=m['audit_run'],bundle_inputs=m['input_run'],panels=m['panels'],field_check=True)
    return items,ctl/'app-data.json',ap,p,ledgers,data


def copy_models(t,folder,app,model_input):
    stock={}
    sources={}
    for part in app['receipt']['panels']:
        pub,v,m=parent(part['run'],'native')
        reg=m['native']
        t.source(m['run_id'],'native',[m['model'],'engine.json',*[reg+'/'+f for f in
                           ('clock.json','result.json','engine.json','complete.txt')]])
        check(attest_run(m['run_id'])==part,'source seal')
        group=m['group']
        delivery=folder/'AnyLogic'/MODELS[group]
        delivery.mkdir(parents=True,exist_ok=False)
        model=Path(shutil.copyfile(v/m['model'],delivery/Path(m['model']).name))
        check(digest(model)==m['model_sha256'] and ple._embedded(model)==identity(subset(model_input,group)),
              'model copy identity')
        sources[group]=dict(model=model.relative_to(folder).as_posix(),sha256=digest(model),run=m['run_id'],
                            engine=read(pub/'engine.json'))
        book=read(v/reg/'result.json')
        for key,log in book.items():
            check(log['ops']==app['arms'][key]['ops'] and log['locks']==app['arms'][key]['locks'],'native identity')
            stock[key]=log['stock']
    return sources,stock


def export_data(t,folder,ap,p,app,ledgers,stock):
    loc=folder/'台账'
    public=export.export_public(t.out/'tables',read(ap/'summaries.json'),read(ap/'resources.json'),
                                read(p/'diagnostics.json'),read(ap/'matched.json'))
    shutil.copytree(t.out/'tables',loc)
    private=export.export_controlled(loc,app['arms'],ledgers,stock)
    totals=app['receipt']['totals']
    for label,key in [('07_票据','orders'),('09_车次','trips'),('10_车内位置','units'),
                      ('11_作业流水','ops'),('12_资源占用','locks')]:
        check(private[label]['rows']==totals[key],'export coverage')
    index={**public,**private}
    check(all(digest(loc/(k+'.csv'))==v['sha256'] for k,v in index.items()),'csv copies')
    dump(t.out/'exports.json',index)
    return index


def guide(folder,models,app,tables):
    lines=['# 临沂仓运研究 · LY-OPS-1.0','',
       '本目录含企业衍生记录与模型输入，仅供本地研究。使用时保留原始交付副本。文件内的研究票号已替代原票号，金额与事件仍属受控明细。',
       '', '## 先看离线页面','',
       '用新版 Chrome 或 Edge 打开 [临沂仓运研究.html](临沂仓运研究.html)，不必开启服务器。页面只读，校验失败会停止展示。',
       '',
       '1. 打开情景对照，默认查看 RETURN 条件回线。切换到场和扫描两种时效口径。点击每行情景查看相对于其指定对照的共同票变化。',
       '2. 在仓内回放中选择条件回线、隔离或时钟差，点击事件跳转。格位区分已预留与已接托，岗位与设备视图可查持续占用。',
       '3. 在装车剖面选择双层样车或隔板样车，再点安装、首具或末具。点击单元回查原票。立体图为分步示意。',
       '4. 经营核算允许临时试填统一车费，空值不当作零。登记合计、净运费均为收入代理，实际毛利、实际签收和罚款金额未验证。',
       '',
       '## 核对 AnyLogic','',
       '两个原生工程对应同一版本，名称相同。先把需要查看的整个工程子目录复制到本地可写目录，每次只打开一个项目。使用 AnyLogic 8.9.10 个人学习版，在工程树中运行 Simulation 看动态计数，Audit 用于全速复核。结果另写到相应工程目录下的 Warehouse_实验名_编号 文件夹。随包的两份工程已用 Audit 分别实际运行。再次运行属于新增复现，需另建批次。',
       '']
    for group,m in models.items():
        lines.extend([f'- [{MODELS[group]}]({m["model"]}) 覆盖 '+ '、'.join(m['engine']['scenarios'])+'。',
                      '  原生归档编号为 '+m['run']+'。'])
    lines+=['','## 台账索引','',
            '所有 CSV 使用带 BOM 的 UTF-8。所有时刻以北京时间 2026 年 4 月 1 日零时为原点，采用整数秒，区间含起点、不含终点。'
            '主体为研究票 C、搬运单元 C.序号或车次 T。每一情景独立编号，跨情景只能按研究票号配对。空白表示未知或不适用。'
            '旧 BASE 不设接收区、有限移交或号位日历。金额有分和元两种单位，以列名为准。比例列取 0 至 1。',
            '',
            '表 01 至 06 是情景汇总。表 07 至 14 是逐票、逐段、逐车、逐件组、作业、设备占用、分区和库存流。'
            '区间重叠时作业服务秒和占用秒不得相加。移区交接允许双区预留，不能把两区票数直接相加当成货数。',
            '','| 表 | 数据行 |','|---|---:|']
    for key,info in tables.items():
        lines.append(f'| [{key}](台账/{key}.csv) | {info["rows"]:,} |')
    lines+=['','实车放行关闭。旧 BASE 是复现参照。按当前新增风险口径回看有 4 票冲突，不能列入现行规则通过范围。',
            '研究页、工程与台账的 SHA-256 在同目录校验清单中。数据审计清单 SHA-256 为 '+app['audit']+'。']
    (folder/'使用说明.md').write_text('\n'.join(lines)+'\n',encoding='utf8')

def assemble(t,source):
    folder=t.private/'交付'
    folder.mkdir()
    t.note('lineage and source coverage')
    app,content,ap,p,ledgers,data=sources(t,source)
    t.note('read and verify both embedded native models')
    models,stock=copy_models(t,folder,app,data)
    t.note('build offline review')
    subprocess.run(['node',str(HERE/'bundle.mjs'),str(content),str(folder)],cwd=ROOT,check=True,timeout=90)
    built=read(folder/'build.json')
    check(built['payload']==digest(content) and built['sha256']==digest(folder/browser.TITLE),'local artifact')
    t.note('write and count ledgers')
    tables=export_data(t,folder,ap,p,app,ledgers,stock)
    guide(folder,models,app,tables)
    report=browser.probe(folder/browser.TITLE,t.private/'browser',app)
    check(report['status']=='PASS' and report['file']==built['sha256'] and report['negative']=='REJECTED','browser check')
    dump(t.out/'browser.json',report)
    dump(t.out/'package.json',dict(models=models,offline=built,tables=len(tables),review=app['audit']))
    manifest=walk(folder)
    dump(folder/'SHA256.json',manifest)
    check(all(digest(folder/k)==h for k,h in read(folder/'SHA256.json').items()),'receipt verification')
    dump(t.out/'delivery.json',manifest)
    t.note('delivery checked')


if __name__=='__main__':
    key,=sys.argv[1:]
    files=['export.py','handover.py','income.py','semantics.py','native.py','browser.py','bundle.mjs',
           OLD/'ple.py',OLD/'Ple.java.txt',OLD.parent/'linyi_automation/browser_check.py',ROOT/'package.json',
           ROOT/'package-lock.json',ROOT/'tsconfig.json',ROOT/'src/vite-env.d.ts',
           *[f for f in UI.rglob('*') if f.is_file()],*ROOT.glob('tests/test_linyi_operations_rig*.mjs')]
    with Run('handover','handover '+key,files,dict(source=key,publish=False,release=False)) as t:
        assemble(t,key)
