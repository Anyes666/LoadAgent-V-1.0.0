"""从时效保护批次本地回收摘要生成五臂配对表。随控制器独立冻结，只依赖标准库。"""
import csv
import json
import re
import sys
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median
from tempfile import NamedTemporaryFile

FIRST = 108004
BASE = 'near_start'
ARMS = (BASE, 'guard', 'cover80', 'limit30', 'residual')
HORIZONS = {'short': '短期到货（1–3 天）', 'continuous': '连续到货（21 天）'}
GATES = ('ECONOMICS_AND_CAPACITY', 'AGED_SERVICE', 'WAIT')
DESIGN = 'profile repeat seed days mix arrival lane_skew price stops multi pressure probe_cents'.split()
COUNTS = ('orders within_24h within_48h departed pending dispatched_trips accepted_trips '
          'actual_placements_checked native_decisions transport_cents wait_cents cost_cents '
          'cutoff_cents cutoff_count guard_skips').split()
PAIRS = 'earlier same later unpaired delayed_2h delayed_6h'.split()
DIFFS = ('within_24h within_48h pending total_seconds transport_cents wait_cents '
         'cost_cents cost_ex_cutoff_cents').split()
FIELDS = ['index', 'sample', 'horizon', *DESIGN, 'planned_orders', 'rounding_loss', 'units', 'arm', 'mode', 'data_hash',
          'config_hash', 'selector_sha', 'order_outcomes', *COUNTS, 'cost_ex_cutoff_cents',
          'rmst48_hours', 'total_seconds', *GATES, 'selectors', 'calls', 'seconds', 'started',
          'ended', *PAIRS, 'worst_delay_seconds', *('delta_' + k for k in DIFFS)]


@contextmanager
def _atomic(path):
    stream = NamedTemporaryFile('w', encoding='utf8', newline='', dir=path.parent, delete=False)
    tmp = Path(stream.name)
    try:
        with stream:
            yield stream
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _parse(path):
    doc = json.loads(path.read_text(encoding='utf-8-sig'))
    status = doc['status']
    _require(status == 'PASS', status if status in ('FAILED', 'PARTIAL') else '组未通过')
    i, n, d = doc['index'], doc['tickets'], doc['design']
    planned = d['tickets']
    expected = planned
    if i >= FIRST:
        a,b = (i-4)%3, (i-4)//3%3
        long_run = bool(i%2)
        skew = (a-b)%3
        _require(planned==((840,1344,1848) if long_run else (120,360,720))[a]
                 and d.get('lane_skew',skew)==skew
                 and d['days']==(21 if long_run else 1+(a+b)%3),'样本设计与预登记不符')
        # 冻结版本逐线路向下取整。只接收与该精确分配规则一致的实际输入。
        weights = ((1,1,1,1),(4,2,1,1),(7,1,1,1))[skew]
        expected = sum(planned*w//sum(weights) for w in weights)
    _require(type(i) is int and i >= 0 and path.name == f'case_{i:07d}.json'
             and doc['source'] == 'synthetic' and d['index'] == i and d['seed'] == 202612240000+i
             and type(n) is int and n > 0 and n == expected
             and type(doc['units']) is int and doc['units'] >= n, '样本身份异常')
    if i < 4:
        _require(d['profile'] == ('at_gate', 'below_gate', 'above_gate', 'below_cost')[i], '探针异常')
    else:
        _require(d['profile'] == f'oa27_{(i-4)%27:02d}' and d['repeat'] == (i-4)//27, '分层异常')
    horizon = d.get('horizon', 'short' if i < FIRST else None)
    _require((horizon == 'short' and d['days'] in (1, 2, 3))
             or (horizon == 'continuous' and d['days'] == 21), '到货天数异常')
    _require([a['arm'] for a in doc['arms']] == list(ARMS), '实验臂或顺序异常')
    base = doc['arms'][0]
    group = {}
    for a in doc['arms']:
        arm = a['arm']
        _require(a['status'] == 'PASS' and a['mode'] == BASE, '实验臂未通过或模式异常')
        _require(all(re.fullmatch('[0-9a-f]{64}', h) for h in (doc['sha256'], a['config_hash'])),
                 '缺少有效哈希')
        gates, selectors = a['gates'], a['selectors']
        values = [a[k] for k in (*COUNTS, *PAIRS, 'worst_delay_seconds')]
        values.extend(gates.values())
        values.extend(selectors.values())
        _require(all(type(v) is int and v >= 0 for v in values)
                 and a['orders'] == n == a['departed'] + a['pending']
                 and a['within_24h'] <= a['within_48h'] <= a['departed']
                 and type(a['rmst48_hours']) in (int, float) and 0 <= a['rmst48_hours'] <= 48
                 and a['cost_cents'] == a['transport_cents'] + a['wait_cents']
                 and a['cutoff_cents'] <= a['wait_cents']
                 and (a['cutoff_count'] or not a['cutoff_cents']), '指标或账目异常')
        _require(set(gates) <= set(GATES) and sum(gates.values()) == sum(selectors.values())
                 and sum(gates.values()) - gates.get('WAIT', 0) == a['accepted_trips']
                 == a['dispatched_trips'], '放行计数异常')
        worst = a['worst_delay_seconds']
        _require(sum(a[k] for k in PAIRS[:4]) == n
                 and max(base['pending'], a['pending']) <= a['unpaired'] <= base['pending'] + a['pending']
                 and a['delayed_6h'] <= a['delayed_2h'] <= a['later']
                 and bool(a['later']) == (worst > 0)
                 and bool(a['delayed_2h']) == (worst > 7200)
                 and bool(a['delayed_6h']) == (worst > 21600)
                 and (arm != BASE or (a['same'] == a['departed'] and not a['guard_skips'])),
                 '逐票配对异常')
        row = {key: a.get(key) for key in FIELDS}
        row.update({key: d.get(key) for key in DESIGN})
        row.update(index=i, sample='retest' if i < FIRST else 'main', horizon=horizon,
                   planned_orders=planned,rounding_loss=planned-n,units=doc['units'], data_hash=doc['sha256'],
                   cost_ex_cutoff_cents=a['cost_cents'] - a['cutoff_cents'],
                   total_seconds=round(a['rmst48_hours'] * n * 3600))
        row.update({key: gates.get(key, 0) for key in GATES})
        for key in ('selectors', 'calls'):
            row[key] = json.dumps(a[key], ensure_ascii=False, sort_keys=True)
        group[arm] = row
        row.update({'delta_'+k: row[k] - group[BASE][k] for k in DIFFS})
    return group


def _summary(groups, arm):
    keys = [*PAIRS, *COUNTS, 'total_seconds', 'cost_ex_cutoff_cents', *('delta_'+k for k in DIFFS)]
    totals = {k: sum(g[arm][k] for g in groups) for k in keys}
    worst = max((g[arm] for g in groups), key=lambda r: r['worst_delay_seconds'], default=None)
    delay = worst['worst_delay_seconds'] if worst else 0
    totals.update(groups=len(groups), worst_delay_seconds=delay, worst_index=worst['index'] if delay else None)
    for suffix, key in (('', 'delta_cost_cents'), ('_ex_cutoff', 'delta_cost_ex_cutoff_cents')):
        counts = Counter()
        for g in groups:
            r = g[arm]
            slower = r['delta_total_seconds'] > 0
            worse = (slower or r['delta_pending'] > 0 or r['delta_within_24h'] < 0
                     or r['delta_within_48h'] < 0)
            counts['cheaper'] += r[key] < 0
            counts['cheaper_slower'] += r[key] < 0 and slower
            counts['cheaper_worse'] += r[key] < 0 and worse
            counts['cheaper_later'] += r[key] < 0 and r['later'] > 0
        for name in ('cheaper', 'cheaper_slower', 'cheaper_worse', 'cheaper_later'):
            totals[name+suffix] = counts[name]
    return totals


def _tables(groups, totals):
    n = totals[BASE]['orders']
    lines = ['', '|方案|24h 内发车|48h 内发车|未发票数|截尾均值（小时）|发车数|暂缓判断命中次数（含同秒重复）|运输费（元）|等待费（元）|其中截止尾费（元）|合计（元）|剔除后（元）|',
             '|---|' + '---:|'*11]
    for arm, r in totals.items():
        lines.append(f"|{arm}|{r['within_24h']}（{r['within_24h']/n:.2%}）|"
                     f"{r['within_48h']}（{r['within_48h']/n:.2%}）|{r['pending']}|"
                     f"{r['total_seconds']/n/3600:.4f}|{r['dispatched_trips']}|{r['guard_skips']}|"
                     f"{r['transport_cents']/100:,.2f}|{r['wait_cents']/100:,.2f}|"
                     f"{r['cutoff_cents']/100:,.2f}|{r['cost_cents']/100:,.2f}|{r['cost_ex_cutoff_cents']/100:,.2f}|")
    lines += ['', '|方案|提前|相同|延后|无法配对|延后 >2h|延后 >6h|最大延后（小时）|所在组|',
              '|---|' + '---:|'*8]
    for arm in ARMS[1:]:
        r = totals[arm]
        lines.append(f"|{arm}|" + ''.join(f'{r[k]}|' for k in PAIRS)
                     + f"{r['worst_delay_seconds']/3600:.4f}|{r['worst_index'] or '—'}|")
    lines += ['', '|方案|24h 票差|48h 票差|积压票差|均值差（分钟）|含尾费差（元）|去尾费差（元）|降费组|降费且均值变慢组|降费且服务退化组|降费且有延后票组|',
              '|---|' + '---:|'*10]
    for arm in ARMS[1:]:
        r = totals[arm]
        counts = ''.join(f"{r[k]} / {r[k+'_ex_cutoff']}|" for k in
                         ('cheaper', 'cheaper_slower', 'cheaper_worse', 'cheaper_later'))
        lines.append(f"|{arm}|{r['delta_within_24h']:+}|{r['delta_within_48h']:+}|{r['delta_pending']:+}|"
                     f"{r['delta_total_seconds']/n/60:+.3f}|{r['delta_cost_cents']/100:+,.2f}|"
                     f"{r['delta_cost_ex_cutoff_cents']/100:+,.2f}|{counts}")
    lines += ['', '按每组票数检查回收构成。运行时间为同一组五臂耗时之和，仅覆盖有完整耗时的组。', '',
              '|票数/组|已通过组|覆盖层数|有耗时组|耗时中位数（秒）|最长耗时（秒）|',
              '|---:|' + '---:|'*5]
    sizes = defaultdict(list)
    for g in groups:
        sizes[g[BASE]['orders']].append(g)
    for size, subset in sorted(sizes.items()):
        profiles = {g[BASE]['profile'] for g in subset}
        times = [sum(a['seconds'] for a in g.values()) for g in subset
                 if all(type(a['seconds']) in (float, int) and 0 <= a['seconds'] < 1e9 for a in g.values())]
        timing = f'{median(times):.2f}|{max(times):.2f}' if times else '—|—'
        lines.append(f'|{size}|{len(subset)}|{len(profiles)}|{len(times)}|{timing}|')
    return lines


def build(run: Path) -> dict:
    run = Path(run)
    manifest = run/'manifest.json'
    if manifest.exists():
        spec = json.loads(manifest.read_text(encoding='utf-8-sig'))
        _require(spec.get('arms', list(ARMS)) == list(ARMS), '批次实验臂与设计不符')
    groups, retests, errors, samples = [], [], Counter(), []
    for path in sorted((run/'records').glob('case_*.json')):
        try:
            g = _parse(path)
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError) as exc:
            reason = str(exc) if type(exc) is ValueError and len(str(exc)) < 30 else '格式异常'
            errors[reason] += 1
            if len(samples) < 5:
                samples.append(path.stem)
            continue
        (retests if g[BASE]['index'] < FIRST else groups).append(g)
    passed, excluded = len(groups)+len(retests), sum(errors.values())
    n = sum(g[BASE]['orders'] for g in groups)
    tickets = n + sum(g[BASE]['orders'] for g in retests)
    planned = sum(g[BASE]['planned_orders'] for g in groups)
    stats = dict(records=passed+excluded, passed=passed, excluded=excluded, tickets=tickets,
                 planned=planned,rounding_loss=planned-n,
                 jobs=passed*len(ARMS), main=len(groups), main_tickets=n, retests=len(retests),
                 cells=0, paired={a: _summary(groups, a) for a in ARMS}, by_horizon={})
    now = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds')
    lines = ['# 防重复叫车五方案合成仿真实验进展', '', f'{run.name} · {now}', '',
             f'已回收 {passed+excluded:,} 组，五臂共同通过 {passed:,} 组，排除 {excluded:,} 组。'
             f'主样本 {len(groups):,} 组、{n:,} 票。历史合成反例复测 {len(retests)} 组，只逐组展示。'
             f'含复测共 {tickets:,} 票输入（组内只计一次）、{stats["jobs"]:,} 次合格仿真。',
             '', '慢样本可能尚未回收或因限时未完成。两种到货周期分开报告，按已回收票量加权，'
             '不对未回收组补零。层数和规模分布不均时，不能用中途排名选定策略。',
             '', f'已核验主样本的计划量为 {planned:,} 票，实际生成 {n:,} 票。'
             '按线路 7∶1∶1∶1 分配时逐线取整，连续到货 27 层中的 6 层每组 1,344 票变为 1,342 票或 1,848 票变为 1,845 票。'
             '逐组按原始分配公式复核，所有指标使用实际票数。同层各周期的主要方向和货量可能不同，不能将跨周期差异归因于天数。',
             '', '## 方案和读表方法', '',
             '- 各臂沿用 near_start 叫车模式。near_start 为原版，guard 遇任意试装票重叠即暂缓，'
             'cover80 要求同一辆可行旧车覆盖新车试装票数至少 80%。',
             '- limit30 首次重叠时按同线最老待运票计时，满 30 分钟后对该票不再拦截新叫车。'
             'residual 要求在途旧车覆盖最老票、试装票数或单元数达到 S1 开装门槛，'
             '且剔除旧车试装票后同线已到票不足以按原经济门槛再叫车，同样受 30 分钟限制。具体条件见冻结代码。'
             '这个上限只约束拦截判断，单票延误仍可能超过 30 分钟。同一需求可重复命中，次数不能换算为少叫车辆数。',
             '- 差值均为各臂减原版。就绪至发车的 24/48 小时含端点，超过 48 小时或期末未发按 48 小时计入均值。'
             '仅双方均发车时比较逐票发车时刻，其余记为无法配对。延后超过 2、6 小时均用严格大于，后者包含在前者中。',
             '- 降费相关组数均按「含尾费 / 去尾费」列示。均值变慢指组内截尾均值上升。'
             '服务退化指均值变慢、24h 或 48h 内发车票数减少、未发票数增加中至少一项发生。组级指标改善仍可能有个别票延后。',
             '- 合计为仿真运输费与车辆等待费之和。去尾费仅剔除截止时仍在场车辆的等待费，用于敏感性分析。'
             '未计积压票的后续履约成本，不能据此推断企业真实收益。']
    if errors:
        lines += ['', '排除原因包括' + '、'.join(f'{k} {v} 组' for k, v in errors.items()) +
                  '。示例为 ' + '、'.join(samples) + '。']
    for h, title in HORIZONS.items():
        subset = [g for g in groups if g[BASE]['horizon'] == h]
        totals = {a: _summary(subset, a) for a in ARMS}
        cells = Counter(g[BASE]['profile'] for g in subset)
        stats['cells'] += len(cells)
        stats['by_horizon'][h] = dict(groups=len(subset), tickets=totals[BASE]['orders'],
                                      cells=len(cells), paired=totals)
        lines += ['', f'## {title}', '', f"主样本 {len(subset):,} 组、{totals[BASE]['orders']:,} 票，"
                  f'覆盖 {len(cells)}/27 层。']
        if subset:
            lines.extend(_tables(subset, totals))
            lines += ['', 'oa27 各层通过组数（00–26 顺序）为 ' +
                      '、'.join(str(cells[f'oa27_{i:02d}']) for i in range(27)) + '。']
    if retests:
        lines += ['', '## 历史合成反例复测（不纳入主样本）', '',
                  '|组号|方案|提前|相同|延后|无法配对|延后 >2h|延后 >6h|最大延后（小时）|24h 票差|48h 票差|未发票差|均值差（分钟）|含尾费差（元）|去尾费差（元）|',
                  '|---:|---|' + '---:|'*13]
        for g in retests:
            for arm in ARMS[1:]:
                r = g[arm]
                lines.append(f"|{r['index']}|{arm}|" + ''.join(f'{r[k]}|' for k in PAIRS)
                             + f"{r['worst_delay_seconds']/3600:.4f}|{r['delta_within_24h']:+}|"
                             f"{r['delta_within_48h']:+}|{r['delta_pending']:+}|"
                             f"{r['delta_total_seconds']/r['orders']/60:+.3f}|{r['delta_cost_cents']/100:+,.2f}|"
                             f"{r['delta_cost_ex_cutoff_cents']/100:+,.2f}|")
    lines += ['', '逐臂指标见 [results.csv](results.csv)，费用单位为分。sample 列区分 main 和 retest。原始摘要见 records/。']
    with _atomic(run/'results.csv') as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        for g in (*retests, *groups):
            writer.writerows(g[a] for a in ARMS)
    with _atomic(run/'实验进展.md') as stream:
        stream.write('\n'.join(lines) + '\n')
    return stats


if __name__ == '__main__':
    print(json.dumps(build(Path(sys.argv[1])), ensure_ascii=False))
