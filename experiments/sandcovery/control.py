"""只针对本次实验的本机状态显示与有序停止，不销毁任何机器。"""
import argparse
import os
import time
from campaign import ART, GUARD, all_nodes
from collect import BASE, read, cli, shell, require, sha
from provision import timestamp
from pathlib import Path


def main(action):
    study = ART/'RUN_20261225_030048_service'
    if action=='status':
        if (ART/'全部实验.md').exists():
            print((ART/'全部实验.md').read_text(encoding='utf8'))
            return
        print((GUARD/'progress.json').read_text(encoding='utf8'))
        return
    settings=read(GUARD/'controller.json')
    require(sha(Path(settings['cli_path']).read_bytes())==settings['cli_sha256'],'CLI 版本发生变化')
    os.environ['LA_SC_CLI']=settings['cli_path']
    (GUARD/'PAUSE_NEW').touch(exist_ok=True)
    failures=[]
    added = [(study,read(p)) for p in sorted((study/'nodes').glob('*/node.json'))]
    for _,node in all_nodes()+added:
        if timestamp(node['expires'])<=time.time():
            continue
        label,box=node['label'],node['box']
        try:
            remote=cli('sandboxes','getSandbox','--sandbox_id',box)
            require(remote['status']=='running' and remote['id']==box and
                    remote['expires_at']==node['expires'] and remote['cost']['payer']=='vcpu_hours',
                    '实例状态或标识与原记录不符')
            path=BASE+'/sweep_out/sweep'
            req=shell(box,'cd '+path+' && cat run.json')
            import json
            require(json.loads(req)['args'][1:]==list(map(str,node['args'])),'运行范围不符')
            shell(box,'cd '+path+' && touch STOP')
            print(label,'已请求结束在算组后停算。')
        except Exception as exc:
            failures.append(label)
            print(label,str(exc)[:260])
    if failures:
        raise RuntimeError('请核对未完成的停算请求 '+str(failures))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=['status','drain'])
    main(parser.parse_args().action)
