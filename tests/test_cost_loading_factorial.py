"""Small independent checks for the isolated factorial experiment."""
import itertools
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]


def verify_private_engine(root, run):
    sys.path.insert(0, str(root / 'experiments' / 'cost_loading'))
    from run import ARCHIVE, ECONOMIC_RULE, prepare_engine, read
    from prepare import prepare
    prepare_engine(run / 'base_engine', read(ARCHIVE / 'RUN_20261118_21D_FLEET/实验条件.json'), ECONOMIC_RULE)
    engine = prepare(run)
    sys.path.insert(0, str(engine))
    import factor_policy as policy
    from fleet import QUOTES, TRUCKS

    for route in QUOTES:
        for kg, volume in [(0, 0), (10000, 49.98), (18001, 70.57), (66000, 201), (21000, 155)]:
            cases = (
                sum(n * quote for n, quote in zip(counts, QUOTES[route].values()))
                for counts in itertools.product(range(6), repeat=4)
                if sum(n*t['max_kg'] for n,t in zip(counts,TRUCKS.values())) >= kg
                and sum(n*round(t['max_m3']*1_000_000) for n,t in zip(counts,TRUCKS.values())) >= round(volume*1_000_000)
            )
            assert policy.capacity_cover(route, round(kg*1000), round(volume*1_000_000)) == min(cases)

    def order(i, revenue):
        unit = dict(l=1., w=1., h=1., kg=10., can_stack=False, fragile=False, unload_seq=1)
        return dict(id=str(i), ready=i, revenue=revenue, kg=10., m3=1., hus=[unit])

    notes = []
    world = SimpleNamespace(t=100, policy=SimpleNamespace(native_root=run),
                            log=lambda _, record: notes.append(record))
    orders = {str(i): order(i, 100 if i < 4 else 1000) for i in range(10)}
    base = list(orders)[:4]
    original_layout = [object()]
    policy.FLAGS = 'B'
    for state in ('HEURISTIC_NO_LAYOUT', 'TIMEOUT', 'VALIDATION_FAILED'):
        def trial(*args):
            return state, None
        policy.try_layout = trial
        chosen, layout = policy.repair(world, '兰州', {'id': 'SOC1-04-00001'}, 'D1',
                                       base, base, original_layout, orders, 80, 0, {'NO_3D_LAYOUT': 1})
        assert chosen == base and layout is original_layout
        assert notes[-1]['stop'] == 'BUDGET_EXHAUSTED' and len(notes[-1]['attempts']) == 8
        assert all(a['state'] == state for a in notes[-1]['attempts'])
        assert all(a['drop'] != base[0] for a in notes[-1]['attempts'])


def test_capacity_bound_and_exhausted_repair(tmp_path):
    # The versioned engine uses flat imports, so isolate it from other pytest modules.
    subprocess.run(
        [sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve()), str(tmp_path)],
        cwd=ROOT,
        check=True,
    )


if __name__ == "__main__":
    verify_private_engine(ROOT, Path(sys.argv[1]))
