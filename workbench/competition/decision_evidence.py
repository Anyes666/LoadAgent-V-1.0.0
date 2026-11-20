"""Read a decision's contemporaneous policy evidence without rerunning the simulation."""
import hashlib
import json
import os
from functools import lru_cache

from workbench.competition.input import ARCHIVE, ROOT


# Frozen four-line archives predate embedded decision details. Pin both source streams.
LEGACY_TRACES = {
    'RUN-4L02-COST': ('reserve_near', 'COST', 'bf94db17a8c3141293354bf84ed733cec702df90bccd61d35e00dc9d333111d7',
                      '780b76c37087675716dd4b533182f64e92044a47aa39df3bc90f52bdadfe6efa'),
    'RUN-4L02-S1': ('call_near', 'S1', 'd72b36f6a1c1df5349f5212df4aaab1cb9fdc4ea967082fad370935cbee1ed97',
                    '96468f20aa0daf6b92dbf135b1b541655077674a89d789f8d61497129dbf6095'),
}


def batch_reason(count, units, limits):
    reached = []
    if count >= limits['tickets']:
        reached.append(f"票数达到 {limits['tickets']} 票")
    if units >= limits['handling_units']:
        reached.append(f"装载单元数达到 {limits['handling_units']} 个")
    if not reached:
        return ''
    return f"这批货共 {count} 票，折合 {units} 个装载单元。已满足的开装条件是"+'、'.join(reached)


def decision_detail(row, native):
    if not native or (row['decision_id'], row['native_id'], row['t'], row['action']) != (
            native['decision_id'], native['native_id'], native['t'], native['action']):
        return None
    e = native['native_evidence']
    if (row.get('intervened') or e['native_action'] != row['action']
            or e['observed_at'] != row['t'] or e['native_order_ids'] != row['order_ids']):
        return None
    if row['action'] == 'START' and row['admission'] != 'ACCEPTED':
        return None
    action, reason = row['action'], e.get('reason')
    why = ''
    if e['strategy_identity'] == 'COST_V2_REFERENCE_RESERVE_V1':
        context, options = e['forecast_context'], e['options']
        if action == 'WAIT' and reason == 'LOWER_EXPECTED_ROLLING_OBJECTIVE':
            delay = e['selection']['delay_s']
            why = (f"策略比较了立即装车和继续集货。按当时的到货速度和可用车源估算，"
                   f"多收一些货的预期收益高于延迟这批货的代价，因此选择等货。候选方案预计再等 {delay // 60} 分 {delay % 60} 秒，期间仍会重新判断。")
        elif action == 'START' and context['reference_trigger_now']:
            threshold = batch_reason(len(row['order_ids']), len(e['native_placements']), context['reference_thresholds'])
            if not threshold:
                age = row['t'] - context['oldest_ready_seconds']
                threshold = ('最早一票货的等待时间已达到策略时限' if age >= context['service_limit_seconds']
                             else '这批货已达到策略记录的开装条件')
            why = threshold + '。'
            if len(options) == 1 and options[0]['delay_s'] == 0:
                why += '达到条件后，这轮只评估了立即装车。'
        elif action == 'START' and reason == 'IMMEDIATE_MINIMUM_OR_SERVICE_GUARD':
            why = '策略比较了立即装车和继续集货。按这轮的费用、时效与可用车源估算，没有符合条件且更划算的等待方案。'
    elif e['strategy_identity'] == 'S1_BATCH_V2':
        limits, candidate = e['thresholds'], e['candidate']
        if action == 'WAIT' and 'AWAIT_FIXED_BATCH' in reason:
            why = '这批货尚未达到开装所需的票数、装载单元数或车辆利用比例，最早一票货也还在允许等待的时限内。'
        elif action == 'START':
            parts = [batch_reason(len(row['order_ids']), candidate['handling_units'], limits)]
            if 'CAPACITY_BATCH' in reason:
                parts.append(f"重量或体积占比达到 {limits['capacity_fraction']:.0%}")
            if 'MAX_DWELL' in reason:
                parts.append(f"最早一票货已等待至少 {limits['maximum_dwell_seconds'] / 3600:g} 小时")
            why = '，'.join(filter(None, parts))
            if why:
                why += '。'
    if not why:
        return None
    return dict(record=row['decision_id'], why=why, estimate_yuan=row.get('predicted_total_yuan'))


def decision_summary(row):
    return f"{row['route']} · 可调度 {len(row['visible_ready_ids'])} 票 · 本次选中 {len(row['order_ids'])} 票"


@lru_cache(maxsize=2)
def frozen_index(folder, decisions_hash, native_hash):
    def records(name, expected):
        raw = (folder / (name + '.jsonl')).read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected:
            raise ValueError('策略记录版本不匹配')
        return [json.loads(line) for line in raw.splitlines() if line.strip()]
    native = {r['decision_id']: r for r in records('native', native_hash)}
    result = {}
    for r in records('decisions', decisions_hash):
        if r['action'] in ('WAIT', 'START'):
            key = (r['t'], r['action'], decision_summary(r), r['vehicle_id'], r.get('trip_id') or '')
            result[key] = decision_detail(r, native.get(r['decision_id']))
    return result


def evidence_for(model, event):
    if event.get('decision_detail'):
        return event['decision_detail']
    trace = LEGACY_TRACES.get(model['key'])
    if not trace or (model.get('dataset_id'), model.get('input_sha'), model.get('scope')) != (
            'DS-caf8d97ecb68', '4a8c1ab5acd01063d12102ea9abaaf1eaf141eb51cb2e15d856cff92331e2793', 'FOUR_LANE_EXPERIMENT'):
        return None
    subdir, strategy, decisions_hash, native_hash = trace
    vehicle, _, trip = (event.get('vehicle_id') or '').partition(' · ')
    key = (event['at'] - model['start'], event['kind'], event.get('reason'), vehicle, trip if event['kind'] == 'START' else '')
    archive = ARCHIVE if os.environ.get('LOADAGENT_COMPETITION_EXPERIMENTS') else ROOT / 'runtime/private/legacy-competition-traces'
    try:
        return frozen_index(archive / 'RUN_20261118_4L02' / subdir / 'BASE' / strategy, decisions_hash, native_hash).get(key)
    except (OSError, ValueError):
        return None
