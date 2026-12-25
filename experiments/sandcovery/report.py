"""从本地回收的逐组 summary 快照重建配对结果和中文进度报告。"""
import csv
import json
import re
import sys
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

ARMS = ('near_start', 'batch', 'immediate', 'density')
GATES = ('ECONOMICS_AND_CAPACITY', 'AGED_SERVICE', 'WAIT')
DESIGN = 'profile repeat seed days mix arrival lane_skew price stops multi pressure probe_cents'.split()
COUNTS = ('orders within_24h within_48h departed pending dispatched_trips accepted_trips '
          'actual_placements_checked native_decisions transport_cents wait_cents cost_cents').split()
FIELDS = (['index', *DESIGN, 'units', 'arm', 'mode', 'data_hash', 'config_hash', 'selector_sha',
           'order_outcomes', *COUNTS, 'rmst48_hours', *GATES, 'DUE_DENSITY', 'selectors',
           'calls', 'seconds', 'started', 'ended', 'cutoff_cents', 'cutoff_count',
           'cost_ex_cutoff_cents', 'guard_skips', 'earlier', 'same', 'later', 'unpaired', 'worst_delay_seconds'])
BOUNDARY = ('at_gate', 'below_gate', 'above_gate', 'below_cost')


@contextmanager
def _atomic(path):
    f = NamedTemporaryFile('w', encoding='utf8', newline='', dir=path.parent, delete=False)
    tmp = Path(f.name)
    try:
        with f:
            yield f
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _arms(run):
    manifest = run/'manifest.json'
    if not manifest.exists():
        return ARMS
    names = json.loads(manifest.read_text(encoding='utf-8-sig')).get('arms', list(ARMS))
    if (not isinstance(names, list) or not all(isinstance(a, str) for a in names)
            or sorted(names) not in (sorted(ARMS), sorted((*ARMS, 'guard')))):
        raise ValueError('manifest.json 的 arms 与支持的实验设计不符')
    return (*ARMS, 'guard') if 'guard' in names else ARMS


def _parse(path, arms):
    doc = json.loads(path.read_text(encoding='utf-8-sig'))
    _require(isinstance(doc, dict), '格式异常')
    status = doc.get('status')
    _require(status == 'PASS', status if status in ('FAILED', 'PARTIAL') else '组未通过')
    i = doc['index']
    _require(type(i) is int and i >= 0 and path.name == f'case_{i:07d}.json', '组号不符')
    d = doc['design']
    n = doc['tickets']
    _require(doc['source'] == 'synthetic' and d['index'] == i and d['seed'] == 202612240000 + i
             and type(n) is int and n > 0 and d['tickets'] == n, '样本身份不符')
    expected = BOUNDARY[i] if i < 4 else f'oa27_{(i-4)%27:02d}'
    _require(d['profile'] == expected and (i < 4 or d['repeat'] == (i-4)//27), '分层不符')
    _require(isinstance(doc['arms'], list) and len(doc['arms']) == len(arms), '实验臂数不符')
    if i < 4:
        _require(type(d['probe_cents']) is int, '探针收入不符')
    rows = {}
    for a in doc['arms']:
        arm = a['arm']
        _require(arm in arms and arm not in rows and a['status'] == 'PASS'
                 and a['mode'] == ('near_start' if arm in ('density', 'guard') else arm), '实验臂异常')
        _require(all(re.fullmatch('[0-9a-f]{64}', h) for h in (doc['sha256'], a['config_hash'])),
                 '缺少有效哈希')
        gates, selectors = a['gates'], a['selectors']
        values = [a[k] for k in COUNTS] + list(gates.values()) + list(selectors.values())
        _require(all(type(v) is int and v >= 0 for v in values)
                 and a['orders'] == n == a['departed'] + a['pending']
                 and a['within_24h'] <= a['within_48h'] <= a['departed']
                 and type(a['rmst48_hours']) in (int, float) and 0 <= a['rmst48_hours'] <= 48
                 and a['cost_cents'] == a['transport_cents'] + a['wait_cents'], '指标不一致')
        _require(set(gates) <= set(GATES) and sum(gates.values()) == sum(selectors.values())
                 and sum(gates.values()) - gates.get('WAIT', 0) == a['accepted_trips']
                 == a['dispatched_trips'], '放行计数不符')
        row = {key: a.get(key) for key in FIELDS}
        if arm == 'guard':
            _require(type(a['guard_skips']) is int and a['guard_skips'] >= 0, '暂缓次数异常')
        cutoff = a.get('cutoff_cents')
        if cutoff is not None or a.get('cutoff_count') is not None:
            _require(type(cutoff) is int and 0 <= cutoff <= a['wait_cents']
                     and type(a['cutoff_count']) is int and a['cutoff_count'] >= 0, '截止等待费异常')
            row['cost_ex_cutoff_cents'] = a['cost_cents'] - cutoff
        row.update({key: d.get(key) for key in DESIGN})
        row.update(index=i, units=doc['units'], data_hash=doc['sha256'],
                   DUE_DENSITY=selectors.get('DUE_DENSITY', 0))
        row.update({key: gates.get(key, 0) for key in GATES})
        for key in ('selectors', 'calls'):
            row[key] = json.dumps(a[key], ensure_ascii=False, sort_keys=True)
        # 独立检查器按整数秒计算时长。还原组内总秒数，避免浮点误差造成假胜负。
        row['total_seconds'] = round(a['rmst48_hours'] * n * 3600)
        rows[arm] = row
    return rows


def _sum(groups, arm):
    keys = ['within_24h', 'within_48h', 'pending', 'total_seconds', 'transport_cents',
            'wait_cents', 'cost_cents', 'dispatched_trips', *GATES, 'DUE_DENSITY']
    return {k: sum(g[arm][k] for g in groups) for k in keys}


def _delta(group, arm):
    return tuple(group[arm][k] - group['near_start'][k] for k in
                 ('within_24h', 'within_48h', 'pending', 'total_seconds', 'cost_cents'))


def _cases(groups, arm):
    counts = Counter()
    worst = None
    for g in groups:
        h24, h48, pending, sec, cents = _delta(g, arm)
        minutes = sec / (60*g[arm]['orders'])
        worse = h24 < 0 or h48 < 0 or pending > 0 or sec > 0
        counts['worse'] += worse
        counts['cheaper_worse' if worse else 'cheaper_safe'] += cents < 0
        counts['costlier'] += cents > 0
        if worse or cents > 0:
            rank = (pending, -h48, -h24, minutes, cents)
            if worst is None or rank > worst[0]:
                worst = (rank, g[arm]['index'])
    return counts, worst


def _main_tables(groups, n, arms):
    totals = {arm: _sum(groups, arm) for arm in arms}
    base = totals['near_start']
    lines = [
        '## 主样本服务与费用',
        '',
        '从订单就绪计至发车，24/48 小时含端点。平均时长按票加权，超过 48 小时或期末未发均按 48 小时计。',
        '',
        '|方案|24 小时内发车|48 小时内发车|期末积压（票）|截尾均值（小时）|发车数|运输费（元）|车辆等待费（元）|合计（元）|',
        '|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    for arm, t in totals.items():
        lines.append(f"|{arm}|{t['within_24h']}（{t['within_24h']/n:.2%}）|"
                     f"{t['within_48h']}（{t['within_48h']/n:.2%}）|{t['pending']}|"
                     f"{t['total_seconds']/n/3600:.4f}|{t['dispatched_trips']}|"
                     f"{t['transport_cents']/100:,.2f}|{t['wait_cents']/100:,.2f}|{t['cost_cents']/100:,.2f}|")
    lines += ['', '费用为仿真运输费加车辆等待费，含截止时仍在场的车辆等待费。未计积压订单的后续履约成本，不能推断实际净收益。',
              '', '### 同组配对差值', '',
              '各方案减 near_start。以下任一项变差即记服务退化，包括 24 或 48 小时内发车票数减少、积压增加、截尾均值上升。',
              '', '|方案|24h 票差|48h 票差|积压票差|均值差（分钟）|总费用差（元）|服务退化组|降费且退化组|降费且组级指标不降组|增费组|',
              '|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
    examples = []
    for arm in arms[1:]:
        diff = {k: v-base[k] for k, v in totals[arm].items()}
        count, worst = _cases(groups, arm)
        lines.append(f"|{arm}|{diff['within_24h']:+}|{diff['within_48h']:+}|{diff['pending']:+}|"
                     f"{diff['total_seconds']/n/60:+.3f}|{diff['cost_cents']/100:+,.2f}|"
                     f"{count['worse']}|{count['cheaper_worse']}|{count['cheaper_safe']}|{count['costlier']}|")
        if worst:
            (p, h48, h24, minutes, cents), i = worst
            examples.append(f'- {arm} 第 {i} 组，未发 {p:+} 票，48h 内 {-h48:+} 票，24h 内 {-h24:+} 票，'
                            f'均值 {minutes:+.3f} 分钟，费用 {cents/100:+,.2f} 元。')
    if examples:
        lines += ['', '各方案的反例按未发增加、48h 和 24h 内发车减少、均值上升、增费依次取最大值。', '', *examples]
    covered = [g for g in groups if all(g[a]['cutoff_cents'] is not None for a in arms)]
    lines += ['', '### 截止等待费的影响', '',
              f'各方案均有明细的主样本共 {len(covered)}/{len(groups)} 组。空车留场可能持续计费至第 23 天结束，'
              '短期订单尤其受影响。剔除该项仅作敏感性分析，缺失明细不按零处理。']
    if covered:
        lines += ['', '|方案|截止计费条数|截止等待费（元）|含该项费用差（元）|剔除后费用差（元）|',
                  '|---|---:|---:|---:|---:|']
        for arm in arms:
            count = sum(g[arm]['cutoff_count'] for g in covered)
            cost = sum(g[arm]['cutoff_cents'] for g in covered)
            full, net = (sum(g[arm][k] - g['near_start'][k] for g in covered)
                         for k in ('cost_cents', 'cost_ex_cutoff_cents'))
            lines.append(f'|{arm}|{count}|{cost/100:,.2f}|{full/100:+,.2f}|{net/100:+,.2f}|')
    else:
        lines += ['', '剔除截止等待费后的配对差值不可得。']
    lines += ['', '### 放行与候选选择', '',
              '|方案|装载率与贡献达标|满 20 小时放行|继续等待|新增候选选中次数|涉及组数|',
              '|---|---:|---:|---:|---:|---:|']
    for arm, t in totals.items():
        lines.append(f"|{arm}|{t[GATES[0]]}|{t[GATES[1]]}|{t['WAIT']}|{t['DUE_DENSITY']}|"
                     f"{sum(g[arm]['DUE_DENSITY'] > 0 for g in groups)}|")
    lines += ['', '按同车最早就绪票计，满 20 小时优先放行。否则重量或体积利用率至少 50%，且票收入扣除运价及等待费后至少 3,000 元才放行。'
              '补货选择发生在放行之前，等待后可重复选择，次数不能当作新增车次、受益订单数或改善组数。']
    if 'guard' in arms:
        lines += ['', f"guard 共暂缓叫车 {sum(g['guard']['guard_skips'] for g in groups)} 次，"
                  '同一需求可能多次暂缓，不能据此推算少叫车辆数。']
    return lines


def _strata(cells, arms):
    lines = ['', '## 主样本分层', '',
             '仅列已覆盖层。各格依次为相对 near_start 的 24h、48h 内发车票差、积压票差和总费用差（元）。'
             '各层回收进度可能不同，汇总按实际回收样本计算。', '',
             '|层号|组数|票数|' + '|'.join(arms[1:]) + '|新增候选选中次数|',
             '|---|---:|---:|' + '---|'*(len(arms)-1) + '---:|']
    for cell, groups in sorted(cells.items()):
        diffs = []
        for arm in arms[1:]:
            a, b, p, _, c = map(sum, zip(*(_delta(g, arm) for g in groups)))
            diffs.append(f'{a:+} / {b:+} / {p:+} / {c/100:+,.2f}')
        n = sum(g['near_start']['orders'] for g in groups)
        selected = sum(g['density']['DUE_DENSITY'] for g in groups)
        lines.append(f"|{cell[-2:]}|{len(groups)}|{n}|{'|'.join(diffs)}|{selected}|")
    return lines


def _boundary(groups, arms):
    lines = ['', '## 边界组（0–3）', '',
             '十票兰州探针按 6.8 米车、无等待费构造。表内为全组结果，不能据此断定探针的实际车型或放行分支。'
             '各格依次列 24h / 48h 内发车票数、积压票数、总费用（元）、达标 / 满 20 小时放行次数。', '',
             '|组号|探针收入（元）|' + '|'.join(arms) + '|新增选中次数|',
             '|---|---:|' + '---|'*len(arms) + '---:|']
    for g in groups:
        b = g['near_start']
        values = []
        for arm in arms:
            a = g[arm]
            values.append(f"{a['within_24h']} / {a['within_48h']} / {a['pending']} / "
                          f"{a['cost_cents']/100:,.2f} / {a[GATES[0]]} / {a[GATES[1]]}")
        lines.append(f"|{b['index']}|{b['probe_cents']/100:,.2f}|{'|'.join(values)}|{g['density']['DUE_DENSITY']}|")
    lines += ['', '边界组剔除截止等待费后相对 near_start 的费用差（元），缺少配对明细时记作不可得。', '',
              '|组号|' + '|'.join(arms[1:]) + '|', '|---|' + '---:|'*(len(arms)-1)]
    for g in groups:
        base = g['near_start']['cost_ex_cutoff_cents']
        values = []
        for arm in arms[1:]:
            cost = g[arm]['cost_ex_cutoff_cents']
            values.append('不可得' if None in (cost, base) else f'{(cost-base)/100:+,.2f}')
        lines.append(f"|{g['near_start']['index']}|{'|'.join(values)}|")
    return lines


def build(run: Path) -> dict:
    run = Path(run)
    arms = _arms(run)
    groups, boundary, cells = [], [], defaultdict(list)
    errors, samples = Counter(), []
    with _atomic(run/'results.csv') as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS, extrasaction='ignore')
        writer.writeheader()
        for path in sorted((run/'records').glob('case_*.json')):
            try:
                g = _parse(path, arms)
            except (KeyError, TypeError, ValueError, AttributeError, OverflowError) as exc:
                reason = str(exc) if type(exc) is ValueError and len(str(exc)) < 30 else '格式异常'
                errors[reason] += 1
                if len(samples) < 5:
                    samples.append(path.stem)
                continue
            writer.writerows(g[arm] for arm in arms)
            if g['near_start']['index'] < 4:
                boundary.append(g)
            else:
                groups.append(g)
                cells[g['near_start']['profile']].append(g)
    n = sum(g['near_start']['orders'] for g in groups)
    tickets = n + sum(g['near_start']['orders'] for g in boundary)
    passed, excluded = len(groups) + len(boundary), sum(errors.values())
    stats = dict(records=passed+excluded, passed=passed, excluded=excluded, tickets=tickets,
                 boundary=len(boundary), main=len(groups), main_tickets=n, cells=len(cells),
                 density_selected=sum(g['density']['DUE_DENSITY'] for g in groups),
                 density_cases=sum(g['density']['DUE_DENSITY'] > 0 for g in groups))
    now = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds')
    lines = ['# 合成仿真实验进展', '', f'{run.name} · {now}', '',
             f"已回收 {passed+excluded} 组，完整通过 {passed} 组，共 {tickets:,} 票（每组只计一次），排除 {excluded} 组。"
             f"主样本 {len(groups)} 组、{n:,} 票，覆盖 {len(cells)}/27 层。边界样本 {len(boundary)}/4 组单列。",
             '', f'仅汇总已回收且 {len(arms)} 臂均通过的组。未回收组的状态未知。原版 near_start 与 batch、immediate 比较叫车时机。'
             'density 沿用 near_start，仅增加一种补货候选，优先等待满 12 小时的票，档内按每装载单元收入降序。']
    if 'guard' in arms:
        stats['guard_skips'] = sum(g['guard']['guard_skips'] for g in groups)
        lines[-1] += 'guard 沿用 near_start，在可行的在途或在场车辆试装与新叫车方案有任一票重叠时暂缓本次叫车，下次重判。旧车未必能覆盖全部订单。组级服务指标不降仍可能有个别订单延后。'
    if errors:
        lines += ['', '排除原因包括' + '、'.join(f'{k} {v} 组' for k, v in errors.items()) +
                  '。示例为 ' + '、'.join(samples) + '。']
    if groups:
        lines += ['', *_main_tables(groups, n, arms), *_strata(cells, arms)]
        paired = [g for g in groups if all(g[a]['later'] is not None for a in arms)]
        if paired:
            lines += ['', '## 同一票的出发时刻', '',
                      f'有逐票对照的主样本共 {len(paired)} 组。只对双方都发车的订单比较时刻，任一方未发的记入无法配对。',
                      '', '|方案|提前|相同|延后|无法配对|最大延后（小时）|最大延后所在组|',
                      '|---|---:|---:|---:|---:|---:|---:|']
            for arm in arms[1:]:
                counts = [sum(g[arm][k] for g in paired) for k in ('earlier','same','later','unpaired')]
                worst = max((g[arm] for g in paired), key=lambda a:a['worst_delay_seconds'])
                delayed = worst['worst_delay_seconds']
                row = [arm,*counts,f'{delayed/3600:.3f}',worst['index'] if delayed else '—']
                lines.append('|'+'|'.join(map(str,row))+'|')
    else:
        lines += ['', '暂时没有通过的主样本，无法评价一般情形。']
    if boundary:
        lines += _boundary(boundary, arms)
    lines += ['', '逐臂指标、参数和哈希见 [results.csv](results.csv)，费用字段以分计。原始摘要见 records/。']
    with _atomic(run/'实验进展.md') as f:
        f.write('\n'.join(lines) + '\n')
    return stats


if __name__ == '__main__':
    print(json.dumps(build(Path(sys.argv[1])), ensure_ascii=False))
