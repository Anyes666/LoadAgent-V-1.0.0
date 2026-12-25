"""Human-readable experimental conclusion and reproducibility ledger."""
import csv
import json
from collections import Counter,defaultdict
from datetime import datetime,timezone,timedelta
from pathlib import Path
from checks import lines,table
from run import GROUPS,read,save
from analysis_tables import write_table

PROTOCOL="""# 四线路、四月台整票动态配载实验

三日同源构造样本用于开发，21 天历史场景使用冻结的运单与构造装载单元。研究问题是在相同订单、三维校验及履约条件下，成本感知选车、三维失败换票和预约去重如何分别或协同影响费用、装载率与求解时间。

四线各绑定一个月台，两台叉车配对，按线无限社会运力，采用 LINYI-MARKET-20261119-v1。输入期 21 天，收尾 48 小时。S1 可以在 24 票、36 单元、重量或体积 80%、最老满 12 小时四项中命中任一项后提出开装。经营放行要求最老入库票满 20 小时，或重量/体积至少一项 50% 且扣车型报价和已发生等待费后的贡献达到 3,000 元。到场、资源、整票、三维与共同截止时间继续约束实际开装。

A 比较预约时同线已入库货，保持最早可服务票。以剩余货累计重量与体积的整数车型覆盖求报价下界。最靠前的两项再试装一车，对其余订单沿用松弛下界。已承诺到场车辆在月台按原顺序仲裁，防止将已承担的等待费重复作为增量。B 在出现基础补配三维失败记录时，保护最老与满 12 小时的基础成员，从确定性排序的至多 6 张可移出票和每票至多 6 个替代订单，生成一换一或一换二组合，最多完整试装 8 次。沿用原余货运费门槛、作业时限、质量评分以及安全校验，保留可行的初始方案。C 在同一仿真事件内预约车辆和占用整票，后车只按剩余货触发预约；开装确认实际清单并释放差额。取消或到期的幂等释放在构造场景独立测试。

G0 对比两个样本中订单、车次、费用、决策、事件五份冻结记录。G1 要求所有 4,002 票整票发车且入库至发车不超过 48 小时，独立复核通过。G2 同时要求运输及车辆等待费用按分严格降低、车队加权体积装载率严格提高。运输费在发车时入账；到场至开装每车首 30 分钟免费，余时按 120 元/小时计至分，尚在场的车辆在收尾截止结算。G3 要求同机三次业务记录可重复，整批耗时中位数不超过基线两倍。

8 组按 frozen-config.json 的交错顺序串行运行。几何体积按装载单元外廓长宽高（米）相乘，分母为各发车的有效容积之和。各组共用订单、输入准备、报价和安全核验。三次运行评价一致性与计时；费用与效率的因子差值仅解释这一历史场景。成本表不含无可靠报价的人员与设备。只在受控目录保留输入与案例标识。

复跑时从工作台根使用 python -B -X utf8 experiments/cost_loading/run.py all artifacts/cost-loading-experiment/<新批次名>。原批次保留输入和脚本快照、基线及候选引擎、原生依赖身份、冻结配置、原始记录和错误记录。受控历史输入库由实验输入准备步骤读取。
"""
def audit_trials(run):
    logs=[];totals=Counter()
    for ds,folder in [('3d','development'),('21d','factorial/1')]:
        for g in GROUPS:
            if g=='control':continue
            d=run/folder/g
            if not (d/'check.json').exists() or read(d/'check.json').get('status')!='PASS':continue
            src={o['id']:o for o in read(run/'inputs'/(ds+'.json'))}
            top={x['decision']:x for x in lines(d/'world/topups.jsonl')}
            accepted={r['decision_id']:r for r in table(d/'world/trips.csv')}
            reservations={};attempts=Counter();calls=0;swaps=0;limit=0;released=0
            for e in lines(d/'world/factor.jsonl'):
                k=e['kind']
                if k=='B_REPAIR':
                    assert len(e['attempts'])<=8 and set(e['protected'])<=set(e['final']) and e['final']==top[e['decision']]['final_ids']
                    base=set(e['incumbent']);new=set(e['final'])
                    if base!=new:
                        assert len(base-new)==1 and 1<=len(new-base)<=2
                        assert min(e['base'],key=lambda i:(src[i]['ready'],i)) in new
                        assert all(e['t']-src[i]['ready']<43200 for i in set(e['base'])-new)
                        swaps+=e['decision'] in accepted
                    for a in e['attempts']:attempts[a['state']]+=1
                    limit+=e['stop']=='BUDGET_EXHAUSTED'
                elif k=='C_BOOK':
                    assert all(i not in reservations for i in e['ids'])
                    reservations.update(dict.fromkeys(e['ids'],e['vehicle']));calls+=1
                elif k=='C_CONFIRM':
                    owned={i for i,owner in reservations.items() if owner==e['vehicle']}
                    assert set(e['released'])==owned-set(e['actual']) and all(reservations.get(i,e['vehicle'])==e['vehicle'] for i in e['actual'])
                    for i in owned:del reservations[i]
                    released+=len(e['released'])
                elif k in ('A_COMPARE','A_BOOK'):
                    visible=e['ready_ids']
                    assert all(src[i]['ready']<=e['t'] and src[i]['route']==e['route'] for i in visible)
            logs.append(dict(dataset=ds,group=g,attempts=sum(attempts.values()),statuses=dict(attempts),budget_reached=limit,accepted_swaps=swaps,bookings=calls,released= released,terminal_reserved=len(reservations)))
    write_table(run/'tables/mechanism-audit.csv',logs);return logs

def publish(run,groups,base,failed):
    report=run/'report';report.mkdir(exist_ok=True)
    audit=audit_trials(run)
    winners=sorted((g for g,r in groups.items() if r['admitted']),key=lambda g:(groups[g]['cost_cents'],-groups[g]['volume_pct'],groups[g]['median_seconds']))
    text=['# 四线路、四月台配载策略对照实验','',f'21 天有 {len(groups)}/8 组完成全部 3 次正式重复。通过四层门禁的候选为 '+('、'.join(winners) if winners else '0 组')+'。','',
          '| 方案 | 趟数 | 运输费（元） | 等待费（元） | 可核算费用（元） | 费用差（元） | 车队体积率 | 较基线（百分点） | 中位耗时（秒） | 基线倍数 | 入围 |','|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|']
    for g,r in groups.items():
        text.append(f"| {g} | {r['trips']} | {r['transport_cents']/100:,.2f} | {r['waiting_cents']/100:,.2f} | {r['cost_cents']/100:,.2f} | {(r['cost_cents']-base['cost_cents'])/100:+,.2f} | {r['volume_pct']:.4f}% | {r['volume_pct']-base['volume_pct']:+.4f} | {r['median_seconds']:.2f} | {r['time_ratio']:.3f} | {'通过' if r['admitted'] else '基线' if g=='control' else '未入围'} |")
    text+=['','## 费用、空间和服务的来源','',
           f"21 天基线 {base['shipped']} 票全发，逐件体积 {float(base['cargo_m3']):,.6f} m³，车队有效容积 {float(base['capacity_m3']):,.3f} m³。固定这批货时，加权体积率变化由实际发车的容积总和决定。总费用逐车按冻结报价和等待区间重算，并与截止账本一致。",'']
    for g,r in groups.items():
        if g=='control':continue
        text.append(f"- {g} 使用 {r['trips']-base['trips']:+d} 趟（相对基线），车队容积相差 {float(r['capacity_m3'])-float(base['capacity_m3']):+,.3f} m³。车型为 "+'、'.join(f'{k} {v} 趟' for k,v in r['models'].items())+f"。48 小时内发车 {r['in48']}/{r['orders']} 票，P90 为 {r['p90_h']:.2f} 小时，最长 {r['max_h']:.2f} 小时。")
    text+=['','## 因素贡献与逐车证据','']
    for e in table(run/'tables/factorial-effects.csv'):
        if e['metric'] in ('cost_yuan','volume_pct') and e['available']=='True':
            label='元' if e['metric']=='cost_yuan' else '个百分点'
            text.append(f"- {e['factors']} 对{'可核算费用' if label=='元' else '车队体积装载率'}的配对差值为 {float(e['effect']):+,.3f} {label}。")
    if winners:
        chosen=winners[0];data=groups[chosen]
        route_rows=table(run/'tables/route-analysis.csv');control={r['route']:r for r in route_rows if r['group']=='control'}
        trace=table(run/'tables/trip-crosswalk.csv')
        text+=['',f'优先候选 {chosen} 的逐线变化如下。共享订单最多的原车次用于追溯，整线费用差反映后续重排。','']
        for r in route_rows:
            if r['group']!=chosen:continue
            old=control[r['route']];delta=(int(r['transport_cents'])+int(r['wait_cents'])-int(old['transport_cents'])-int(old['wait_cents']))/100
            text.append(f"- {r['route']}由 {old['trips']} 趟调整为 {r['trips']} 趟，费用变化 {delta:+,.2f} 元。")
        for r in sorted([t for t in trace if t['group']==chosen],key=lambda t:(-int(t['overlap_orders']),t['trip']))[:3]:
            old=next(t for t in trace if t['group']=='control' and t['trip']==r['baseline_overlap_trip'])
            text.append(f"- {r['route']}的 {r['trip']} 使用 {r['model']}，共 {r['orders']} 票，与原 {old['trip']}（{old['model']}）共有 {r['overlap_orders']} 票。所有成员来自原车次 {r['baseline_trips_with_members']}。")
    branches=read(run/'development/branch-results.json')['evaluated']
    text+=['','## 三日机制与适用范围','',f'同源构造样本复核了 2 个静态换车型及 5 个可补整票的已有三维证据。四线分支重放覆盖 {len(branches)} 个相同决策前缀；强制换车型后，用完整后续到货流重算全程费用。','']
    for b in branches:
        text.append(f"- {b['route']}替代方案相对所选方案的预测费用差为 {b['predicted_alternative_minus_original_cents']/100:+,.2f} 元，完整重放差为 {b['realized_alternative_minus_original_cents']/100:+,.2f} 元。")
    text+=['','混装后无法唯一归属到原剩余货的费用，在估价表中保留空值。全因子差值只描述同一历史轨迹，三次重复用于检测业务一致性与耗时。在构造尺寸、承压、站序和仿真报价下取得的改善，需要新的独立时段和物理输入验证。七月台共享与生产预约并发恢复需要独立验收。','',
           '## 复查','',
           '八组结果、四线明细、最低一成车次、逐车成员交叉映射、订单换出明细及次数、预约覆盖及释放、局部估价误差、因素效应和 24 次计时见 tables/。每个运行目录保留原始决策、当时可见输入、坐标、事件、费用及独立校验结果。冻结条件见 experiment-plan.md 与 frozen-config.json。']
    if failed:text+=['',f'存在未完整组 {failed}，相关效应留空。']
    (report/'EXPERIMENT_REPORT.md').write_text('\n'.join(text)+'\n',encoding='utf-8')
    meta=read(run/'manifest.json');meta.update(status='PARTIAL' if failed else 'SUCCESS',ended=datetime.now(timezone(timedelta(hours=8))).isoformat(),admitted=winners,report='report/EXPERIMENT_REPORT.md')
    save(run/'manifest.json',meta)
    save(run/'run_contract.json',dict(status='PARTIAL' if failed else 'COMPLETED',project='LoadAgent',
         run_id=run.name,protocol='experiment-plan.md',config_hash=meta['config_hash'],
         research_question='四线路四月台相同履约、安全和资源条件下，A、B、C 的单独与交互作用如何影响可核算运输与车辆等待费用、车队有效容积利用率及耗时？',
         baseline='S1_BATCH_V2 + ECONOMIC_20H_V1 + UNLIMITED_SOCIAL，采用 LINYI-MARKET-20261119-v1',
         method='三日同源构造样本开发，21 天冻结历史场景三因素两水平全因子配对比较，八组同机交错运行各三次，逐车费用与几何、资源独立复核。'))
    for d in ('raw','figures','logs'):(run/d).mkdir(exist_ok=True)
    save(run/'raw/index.json',dict(baseline='baseline',development='development',main='factorial'))
    save(run/'citations.json',[])
    write_table(run/'claims.csv',[dict(claim='八组配对比较与入围情况',status='LIMITED',evidence_paths='tables/eight-group-comparison.csv;summary.json'),dict(claim='基线业务记录重现',status='VERIFIED',evidence_paths='baseline/3d/parity.json;baseline/21d/parity.json')])

