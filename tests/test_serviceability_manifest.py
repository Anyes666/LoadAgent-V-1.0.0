from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from experiments.serviceability.certificate_run import TINY_TRUCK, box, order, trip, unit
from experiments.serviceability.dispatch_manifest import UNITS, check_dispatch_manifest
from experiments.serviceability.independent_certificate import check_geometry, check_schedule
from experiments.serviceability.manifest_run import PAIR, RED_TEAM, adapt_world, experiment_cases, read_json


def known(*hus, identity='A', ready=2000, volume=.027, **facts):
    handling = dict(fragile=False, can_stack=False, max_top_load_kg=0, unload_seq=1, category='general', shape='box')
    return (order(*(handling | hu for hu in hus), identity=identity)
            | dict(ready=ready, kg=sum(h['kg'] for h in hus), m3=volume) | facts)


def manifest(rows=None, trips=None):
    rows = [known(unit('H'))] if rows is None else rows
    trips = [trip('T', 2000, order_ids=['A'], placements=[box('H', 1)])] if trips is None else trips
    return dict(orders=rows, trips=trips, vehicles={'T': dict(eligible_routes=['L1'], truck=TINY_TRUCK)},
                capacities=dict(dock=1, crew=1, fork=2, staging=52), deadline=3000,
                expected_order_ids=[row['id'] for row in rows], units=UNITS,
                dock_by_route={'L1': 1}, forklifts_by_dock={1: [1, 2]})


class DispatchManifestTests(unittest.TestCase):
    def test_complete_at_exact_readiness_and_deadline_in_serialized_manifest(self):
        baseline = manifest()
        baseline['deadline'] = baseline['trips'][0]['depart']
        baseline['orders'][0]['latest_departure'] = baseline['deadline']
        frozen = json.loads(json.dumps(baseline))
        result = check_dispatch_manifest(**frozen)
        self.assertEqual(result['status'], 'DEPARTURE_MANIFEST_CERTIFIED')
        self.assertEqual(result['evidence']['assigned_orders'], {'A': 'T'})

    def test_released_too_early_and_cutoffs(self):
        baseline = manifest()
        baseline['orders'][0]['ready'] = 2001
        self.assertEqual(check_schedule(baseline['trips'], baseline['capacities'])['status'], 'SCHEDULE_CERTIFIED')
        self.assertEqual(check_dispatch_manifest(**baseline)['reason'], 'ORDER_NOT_READY_AT_START')
        baseline['orders'][0]['ready'] = 2000
        baseline['orders'][0]['latest_departure'] = baseline['trips'][0]['depart'] - 1
        self.assertEqual(check_dispatch_manifest(**baseline)['reason'], 'ORDER_DEPARTURE_DEADLINE')

    def test_missing_manifest_sources_and_hu_dimensions(self):
        baseline = manifest()
        for field in ('orders', 'vehicles', 'expected_order_ids', 'deadline', 'units', 'dock_by_route', 'forklifts_by_dock'):
            with self.subTest(field=field):
                self.assertEqual(check_dispatch_manifest(**(baseline | {field: None}))['status'], 'INCOMPLETE_MANIFEST')
        for key in ('ready', 'm3'):
            data = deepcopy(baseline)
            del data['orders'][0][key]
            self.assertEqual(check_dispatch_manifest(**data)['status'], 'INCOMPLETE_MANIFEST')
        del baseline['orders'][0]['hus'][0]['h']
        self.assertEqual(check_dispatch_manifest(**baseline)['reason'], 'MISSING_HU_FACT')
        data = manifest()
        del data['orders'][0]['hus'][0]['can_stack']
        self.assertEqual(check_dispatch_manifest(**data)['reason'], 'MISSING_HU_FACT')

    def test_whole_order_scope_and_duplicates(self):
        baseline = manifest([known(unit('H')), known(unit('J'), identity='B')])
        self.assertEqual(check_dispatch_manifest(**baseline)['reason'], 'MISSING_REQUIRED_ORDERS')
        self.assertEqual(check_dispatch_manifest(**(baseline | {'expected_order_ids': ['A']}))['reason'],
                         'ORDER_CATALOG_SCOPE_MISMATCH')
        duplicate = baseline['trips'][0] | {'id': 'SECOND'}
        self.assertEqual(check_dispatch_manifest(**(baseline | {'trips': [*baseline['trips'], duplicate]}))['reason'],
                         'ORDER_ASSIGNED_TWICE')

    def test_source_orders_unmask_smaller_hu_count_staging_and_future(self):
        rows = [known(unit('A'), unit('B'), volume=.054)]
        forged = trip('T', 2000, order_ids=['A'], placements=[])
        case = manifest(rows, [forged])
        self.assertEqual(check_dispatch_manifest(**case)['reason'], 'TRIP_HU_COUNT_MISMATCH')
        case['trips'][0]['hu_count'] = 2
        self.assertEqual(check_dispatch_manifest(**case)['reason'], 'LARGEST_ORDER_HU_MISMATCH')
        case['trips'][0]['largest_order_hu'] = 2
        case['trips'][0]['load_end'] += 30
        case['trips'][0]['depart'] += 30
        self.assertEqual(check_dispatch_manifest(**(case | {'staging_mode': 'whole_ticket'}))['evidence']['schedule']['reason'],
                         'STAGING_REQUIREMENT')

    def test_layout_container_and_declared_freight_capacity(self):
        case = manifest([known(unit('H'), volume=2)])
        self.assertEqual(check_geometry(case['orders'], case['trips'][0]['placements'], TINY_TRUCK)['status'], 'GEOMETRY_CERTIFIED')
        self.assertEqual(check_dispatch_manifest(**case)['reason'], 'DECLARED_VEHICLE_CAPACITY_EXCEEDED')
        case['orders'][0]['m3'] = 1.0000001
        self.assertEqual(check_dispatch_manifest(**case)['status'], 'MEASUREMENT_INDETERMINATE')
        case['orders'][0]['m3'] = .027
        self.assertEqual(check_dispatch_manifest(**(case | {'units': 'all-centimetres'}))['reason'], 'UNSUPPORTED_UNIT_CONTRACT')
        shipped = case['trips'][0]['placements'][0]
        shipped['vehicle_id'] = 'WRONG'
        self.assertEqual(check_dispatch_manifest(**case)['reason'], 'LAYOUT_CONTAINER_MISMATCH')
        del shipped['vehicle_id']
        case['vehicles']['T']['truck'] = TINY_TRUCK | {'width_cm': 20}
        self.assertEqual(check_dispatch_manifest(**case)['evidence']['geometry']['status'], 'GEOMETRY_INFEASIBLE_PROVEN')

    def test_rounding_cannot_admit_overlap_or_prove_tiny_boundary_failure(self):
        rows = [known(unit('A'), unit('B'), volume=.054)]
        slightly_overlapping = [box('A', 1, origin=(50, 35, 0)), box('B', 2, origin=(20.00000004, 35, 0))]
        case = manifest(rows, [trip('T', 2000, count=2, order_ids=['A'], placements=slightly_overlapping)])
        self.assertEqual(check_geometry(rows, slightly_overlapping, TINY_TRUCK)['status'], 'GEOMETRY_CERTIFIED')
        self.assertEqual(check_dispatch_manifest(**case)['status'], 'MEASUREMENT_INDETERMINATE')
        one = manifest([known(unit('H', l=.6), volume=.054)], [trip('T', 2000, order_ids=['A'], placements=[
            box('H', 1, origin=(-.00000008, 35, 0), sides=(60, 30, 30))])])
        verdict = check_dispatch_manifest(**one)
        self.assertEqual(verdict['status'], 'MEASUREMENT_INDETERMINATE')
        self.assertEqual(verdict['evidence']['geometry']['evidence']['exact'], 'BODY_BOUNDARY')
        accurate = manifest([known(unit('H', kg=10.0001))])
        self.assertEqual(check_dispatch_manifest(**accurate)['status'], 'DEPARTURE_MANIFEST_CERTIFIED')

    def test_near_axis_threshold_is_not_infeasibility(self):
        a = unit('A', l=.5, w=.6, h=.6)
        b = unit('B', l=.50000000025, w=.6, h=.6)
        rows = [known(a, b, volume=.36)]
        placements = [box('A', 1, origin=(50, 20, 0), sides=(50, 60, 60)),
                      box('B', 2, origin=(0, 20, 0), sides=(50.000000025, 60, 60))]
        case = manifest(rows, [trip('T', 2000, count=2, order_ids=['A'], placements=placements)])
        verdict = check_dispatch_manifest(**case)
        self.assertEqual(verdict['status'], 'MEASUREMENT_INDETERMINATE')
        self.assertEqual(verdict['evidence']['geometry']['evidence']['exact'], 'NO_AXIS_SEPARATES_HU_PAIR')

    @unittest.skipUnless((PAIR / 'orders.json').is_file() and RED_TEAM.is_file(), 'local frozen research artifacts are absent')
    def test_two_real_replay_arms_and_reviewer_negatives(self):
        for case, supplied, status, reason in json.loads(json.dumps(experiment_cases(PAIR, RED_TEAM))):
            with self.subTest(case=case):
                result = check_dispatch_manifest(**supplied)
                self.assertEqual((result['status'], result['reason']), (status, reason))

    @unittest.skipUnless((PAIR / 'orders.json').is_file(), 'local frozen research artifacts are absent')
    def test_adapter_refuses_omitted_commitments(self):
        orders = read_json(PAIR / 'orders.json')
        with TemporaryDirectory() as temporary:
            destination = Path(temporary)
            for filename in ('orders.csv', 'trips.csv', 'config.json', 'events.jsonl', 'terminal_vehicles.json'):
                data = (PAIR / 'normal' / filename).read_bytes()
                (destination / filename).write_bytes(data)
            events = destination / 'events.jsonl'
            with events.open('a', encoding='utf-8') as stream:
                stream.write(json.dumps(dict(kind='CALLED', vehicle_id='UNBOUND', cycle=1, t=72000)) + '\n')
            with self.assertRaisesRegex(ValueError, 'UNBOUND_VEHICLE_COMMITMENTS'):
                adapt_world(destination, orders)


if __name__ == '__main__':
    unittest.main()
