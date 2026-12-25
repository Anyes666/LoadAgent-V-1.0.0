"""Generate small, synthetic loading fixtures for the local rule walkthrough.

No enterprise input. Each fixture is one homogeneous queue of whole tickets.
Run from the workbench root in a fresh Python process.
"""
from pathlib import Path
import hashlib
import json
import sys

ROOT = Path(__file__).resolve().parents[2]
ENGINE = ROOT / 'warehouse_execution/competition_docks/economic_20h'
NATIVE = ROOT / 'engines/competition/RUN_20261118_4L02/scratch/native'
sys.path.insert(0, str(ENGINE))
from batch_pack import pack_orders, certify_orders
from constraints import ordered_check
from loading_sequence import sequence
from fleet import TRUCKS


# Quantities in mm and kg. No parcel data is taken from enterprise files.
GOODS = [
    dict(name='标准托盘', size=[1100, 1000, 1200], kg=550, units=1, bearing=550, fragile=False),
    dict(name='易碎禁压', size=[1200, 1000, 1350], kg=180, units=1, bearing=0, fragile=True),
    dict(name='整票双托', size=[1200, 1000, 1050], kg=900, units=2, bearing=900, fragile=False),
]


def ticket(kind, i):
    length, width, height = [mm / 1000 for mm in kind['size']]
    units = [dict(id=f'{i:02d}-{j}', kg=kind['kg'], pieces=1, l=length, w=width, h=height,
                  fragile=kind['fragile'], can_stack=kind['bearing'] > 0,
                  max_top_load_kg=kind['bearing'], shape='box', category='general', unload_seq=1)
             for j in range(kind['units'])]
    return dict(id=f'{i:02d}', route='SINGLE_HANDOFF', kg=kind['kg']*len(units),
                m3=length*width*height*len(units), pieces=len(units), hus=units)


def layouts(kind, truck):
    rows = []
    result = [None]
    for i in range(1, 52 // kind['units'] + 1):
        rows.append(ticket(kind, i))
        ids, plan = pack_orders(rows, truck=truck)
        # Only expose exact, approved prefixes. Failure does not prove infeasibility.
        if ids != [r['id'] for r in rows]:
            break
        hus = {h['id']: h for r in rows for h in r['hus']}
        plan = sequence(plan, hus)
        ordered_check(plan, hus, truck)
        actual, checks = certify_orders(rows, plan, 'SIM', NATIVE, truck)
        assert len(checks) == 14 and all(c['status'] in ('pass', 'report_only') for c in checks)
        checked = sorted(actual, key=lambda p: p['load_seq'])
        ordered_check(checked, hus, truck)
        result.append(dict(order=[[p[k] for k in ('cargo_id','x','y','z')] for p in checked],
                           reminders=[c['rule_id'] for c in checks if c['status']=='report_only']))
    if len(result) == 1:
        raise ValueError('no approved prefix')
    return result


def main(target):
    grids = [[layouts(goods, t) for t in TRUCKS.values()] for goods in GOODS]
    hashes = {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
              for p in [Path(__file__).resolve(), *(ENGINE / f'{name}.py' for name in
                 ('batch_pack','constraints','loading_sequence','fleet')),
                 *sorted((NATIVE/'snapshots/S1_CROSS_DAY_V1/src/loadagent/domain/rules').glob('*.py'))]}
    out = dict(goods=GOODS, trucks=list(TRUCKS.values()), plans=grids, sha256=hashes)
    with Path(target).open('x', encoding='utf-8') as file:
        json.dump(out, file, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    print([[len(cell)-1 for cell in row] for row in grids])


if __name__ == '__main__':
    main(sys.argv[1])
