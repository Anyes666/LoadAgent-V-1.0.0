"""Observed processing stages; never estimates solver completion percentages."""
import json, os, time
from pathlib import Path

STAGES = ['检查输入', '策略计算', '生成回放', '保存结果']
STAGE_INDEX = {'CHECKING': 0, 'SOLVING': 1, 'BUILDING': 2, 'SAVING': 3}

def publish(directory, stage, message, **details):
    if stage not in STAGE_INDEX: raise ValueError('未知计算阶段')
    directory = Path(directory)
    row = {'stage': stage, 'message': message, 'updated_at': time.time(), **details}
    pending = directory / ('.progress-'+str(os.getpid())+'.tmp')
    pending.write_text(json.dumps(row, ensure_ascii=False, allow_nan=False), encoding='utf8')
    os.replace(pending, directory/'progress.json')

def snapshot(directory, run):
    candidates = []
    for p in [Path(directory)/'progress.json', Path(directory)/'s1/progress.json']:
        try:
            row=json.loads(p.read_text('utf8'))
            if row.get('stage') in STAGE_INDEX and isinstance(row.get('updated_at'),(int,float)): candidates.append(row)
        except (OSError,ValueError,TypeError): pass
    row=max(reversed(candidates),key=lambda p:(p['updated_at'],STAGE_INDEX[p['stage']]),default={})
    status=run['status'];active=status=='计算中'
    completed=STAGE_INDEX.get(row.get('stage'),0)
    message=row.get('message','正在检查冻结输入')
    if status=='完成': completed=4;message='计算完成，结果已保存'
    elif status=='已收班': completed=4;message='仿真已收班，发运与积压结果已保存'
    elif status=='未开始':completed=0;message='等待启动'
    elif status=='排队中':completed=0;message='等待可用计算资源'
    elif status in ('失败','已中断','阻断','部分完成'):
        message={'失败':'计算失败，诊断记录已保留','已中断':'计算已中断，执行现场已保留','阻断':'计算已阻断，请查看原因','部分完成':'部分完成，已有结果已保存'}[status]
    return {**row,'stages':STAGES,'completed_steps':completed,'current_step':min(completed+1,4),
            'message':message,'active':active,'status':status}

def solver_observer(directory):
    last=[0.0]
    def observed(counts):
        # At most four tiny atomic updates per second; keep solver timing intact.
        now=time.monotonic()
        if now-last[0]<.25:return
        last[0]=now
        geometry=counts.get('INVENTORY_GEOMETRY',0)
        if geometry:message=f'正在进行第{geometry}次装载验证'
        elif counts.get('COST_ARRANGEMENTS'):message=f"正在进行第{counts['COST_ARRANGEMENTS']}轮方案搜索"
        elif counts.get('S1_CANDIDATES'):message='正在组单、选车与验证装载方案'
        else:message='正在初始化调度策略'
        try:publish(directory,'SOLVING',message,search_rounds=counts.get('COST_ARRANGEMENTS',0),geometry_calls=geometry)
        except OSError:pass  # A transient telemetry write must not abort a solver.
    return observed
