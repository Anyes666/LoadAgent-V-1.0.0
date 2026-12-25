import unittest

from experiments.serviceability.certificate_run import (
    BOUNDARY, CAPACITIES, TINY_TRUCK, box, geometry_cases, order, schedule_cases, trip, unit,
)
from experiments.serviceability.independent_certificate import check_geometry, check_schedule, classify_outcome


class GeometryCertificateTests(unittest.TestCase):
    @unittest.skipUnless((BOUNDARY / 'witnesses.json').is_file(), 'local frozen research artifacts are absent')
    def test_frozen_and_constructed_evidence_statuses(self):
        for row in geometry_cases(BOUNDARY):
            with self.subTest(case=row['id']):
                arguments = {k: v for k, v in row.items() if k not in ('id', 'expected', 'source')}
                self.assertEqual(classify_outcome(**arguments)['status'], row['expected'])

    def test_missing_extra_and_duplicate_units(self):
        tickets = [order(unit('A'), unit('B')), order(unit('C'), identity='T2')]
        for placements in ([box('A', 1)], [box('A', 1), box('C', 2)], [box('A', 1), box('A', 2)]):
            with self.subTest(placements=placements):
                answer = check_geometry(tickets, placements, TINY_TRUCK, ['T1'])
                self.assertEqual(answer['reason'], 'WHOLE_ORDER_HU_SET')
        self.assertEqual(check_geometry(tickets, [box('C', 1)], TINY_TRUCK, ['T2'])['status'], 'GEOMETRY_CERTIFIED')

    def test_fixed_axis_incompatibility_is_a_proof_at_low_aggregate_fill(self):
        answer = classify_outcome([order(unit('A', .6), unit('B', .6))], TINY_TRUCK, search_status='TIMEOUT')
        self.assertEqual((answer['status'], answer['reason']), ('GEOMETRY_INFEASIBLE_PROVEN', 'NO_AXIS_SEPARATES_HU_PAIR'))
        self.assertEqual(answer['evidence']['axis_sums_nm'], (1_200_000_000,) * 3)

    def test_orientation_boundary_clearance_and_reservation(self):
        freight = [order(unit('A'))]
        cases = [
            (box('A', 1, orientation=1), TINY_TRUCK, 'FIXED_ORIENTATION_OR_DIMENSION'),
            (box('A', 1, origin=(-1, 35, 0)), TINY_TRUCK, 'BODY_BOUNDARY'),
            (box('A', 1), TINY_TRUCK | {'front_clearance_cm': 40}, 'FRONT_CLEARANCE'),
            (box('A', 1), TINY_TRUCK | {'reserved_x_cm': [(30, 50)]}, 'RESERVED_SPAN'),
            (box('A', 1, origin=(0, 35, 0)), TINY_TRUCK, 'CARGO_CG_RANGE'),
        ]
        for placement, body, reason in cases:
            with self.subTest(reason=reason):
                self.assertEqual(check_geometry(freight, [placement], body)['reason'], reason)

    def test_positive_contact_and_ancestor_load(self):
        positions = [box('A', 1), box('B', 2, origin=(35, 35, 30)), box('C', 3, origin=(35, 35, 60))]
        valid = [order(unit('A', kg=15), unit('B', kg=7), unit('C', kg=6))]
        verified = check_geometry(valid, positions, TINY_TRUCK)
        self.assertEqual(verified['status'], 'GEOMETRY_CERTIFIED')
        self.assertEqual(verified['evidence']['above_g'], {'A': 13000, 'B': 6000})
        overloaded = [order(unit('A'), unit('B', kg=7), unit('C', kg=6))]
        self.assertEqual(check_geometry(overloaded, positions, TINY_TRUCK)['reason'], 'ANCESTOR_LOAD')
        unsupported = [positions[0], box('B', 2, origin=(36, 35, 30)), positions[2]]
        self.assertEqual(check_geometry(valid, unsupported, TINY_TRUCK)['reason'], 'INCOMPLETE_INSTALLED_SUPPORT')
        forbidden = [order(unit('A', kg=15, fragile=True), unit('B', kg=7), unit('C', kg=6))]
        self.assertEqual(check_geometry(forbidden, positions, TINY_TRUCK)['reason'], 'FORBIDDEN_STACK')

    def test_insertion_and_unloading_fail_separately(self):
        rear, front = (20, 35, 0), (50, 35, 0)
        cargo = [order(unit('A', unload_seq=2), unit('B', unload_seq=1))]
        first_rear = [box('A', 1, origin=rear), box('B', 2, origin=front)]
        first_front = [box('B', 1, origin=front), box('A', 2, origin=rear)]
        self.assertEqual(check_geometry(cargo, first_rear, TINY_TRUCK)['reason'], 'INSERT_BLOCKED')
        self.assertEqual(check_geometry(cargo, first_front, TINY_TRUCK)['reason'], 'UNLOAD_BLOCKED')
        cargo = [order(unit('A'), unit('B', load_after=['A']))]
        self.assertEqual(check_geometry(cargo, first_front, TINY_TRUCK)['reason'], 'BUSINESS_PRECEDENCE')

    def test_supportable_superset_can_restore_a_bad_centre_of_mass(self):
        a = unit('A', l=1, h=.2, cg_offset_cm=(-30, 0, 0))
        b = unit('B', l=1, h=.2, cg_offset_cm=(30, 0, 0))
        ground = box('A', 1, origin=(0, 35, 0), sides=(100, 30, 20))
        upper = box('B', 2, origin=(0, 35, 20), sides=(100, 30, 20))
        self.assertEqual(check_geometry([order(a)], [ground], TINY_TRUCK)['reason'], 'CARGO_CG_RANGE')
        self.assertEqual(check_geometry([order(a, b)], [ground, upper], TINY_TRUCK)['status'], 'GEOMETRY_CERTIFIED')

    def test_bad_measurements_and_failure_statuses(self):
        self.assertEqual(classify_outcome([order(unit('A', kg=float('nan')))], TINY_TRUCK)['status'], 'INVALID_INPUT')
        self.assertEqual(classify_outcome([order(unit('A', kg=10.0001))], TINY_TRUCK)['reason'], 'MEASUREMENT_OFF_INTEGER_GRID')
        self.assertEqual(classify_outcome([order(unit('A', shape='tube'))], TINY_TRUCK)['reason'], 'UNSUPPORTED_CARGO_CLASS')
        self.assertEqual(classify_outcome([order(unit('A')) | {'kg': 11}], TINY_TRUCK)['reason'], 'ORDER_HANDLING_WEIGHT_MISMATCH')
        self.assertEqual(classify_outcome([order(unit('A', pieces=1)) | {'pieces': 2}], TINY_TRUCK)['reason'],
                         'ORDER_HANDLING_PIECES_MISMATCH')
        for status in ('HEURISTIC_NOT_FOUND', 'TIMEOUT', 'NOT_RUN', 'CANDIDATE_NOT_COVERED'):
            self.assertEqual(classify_outcome([order(unit('A'))], TINY_TRUCK, search_status=status)['status'], status)


class ScheduleCertificateTests(unittest.TestCase):
    def test_frozen_constructed_schedule_outcomes(self):
        for row in schedule_cases():
            with self.subTest(case=row['id']):
                arguments = {k: v for k, v in row.items() if k not in ('id', 'expected', 'source')}
                self.assertEqual(check_schedule(**arguments)['status'], row['expected'])

    def test_dock_and_crew_use_different_release_boundaries(self):
        first = trip('A', 2000)
        same_dock = trip('B', first['load_end'], crew=2, cells=(2,))
        new_dock = trip('B', first['load_end'], dock=2, cells=(2,))
        self.assertEqual(check_schedule([first, same_dock], CAPACITIES)['evidence']['pool'], 'dock')
        self.assertEqual(check_schedule([first, new_dock], CAPACITIES)['status'], 'SCHEDULE_CERTIFIED')

    def test_vehicle_reuse_waits_from_booking_until_return(self):
        first = trip('A', 2000, return_at=3000)
        next_use = trip('B', 4800, vehicle='A', cycle=2)
        self.assertEqual(check_schedule([first, next_use], CAPACITIES)['status'], 'SCHEDULE_CERTIFIED')
        earlier = trip('B', 4799, vehicle='A', cycle=2)
        self.assertEqual(check_schedule([first, earlier], CAPACITIES)['reason'], 'VEHICLE_COMMITMENT_OVERLAP_OR_CYCLE')

    def test_ineligible_vehicle_and_wrong_assignment(self):
        given = trip('A', 2000, eligible_routes=['L2'])
        self.assertEqual(check_schedule([given], CAPACITIES)['reason'], 'VEHICLE_ROUTE_NOT_ELIGIBLE')
        self.assertEqual(check_schedule([trip('A', 2000)], CAPACITIES, dock_by_route={'L1': 2})['reason'], 'WRONG_ROUTE_DOCK')
        self.assertEqual(check_schedule([trip('A', 2000)], CAPACITIES, forklifts_by_dock={1: [3, 4]})['reason'],
                         'WRONG_DOCK_FORKLIFTS')
        self.assertEqual(check_schedule([trip('A', 2000)], CAPACITIES, forklifts_by_dock={'1': [1, 2]})['status'],
                         'SCHEDULE_CERTIFIED')

    def test_same_order_not_assigned_twice(self):
        first = trip('A', 2000)
        second = trip('B', first['depart'], order_ids=['A'])
        self.assertEqual(check_schedule([first, second], CAPACITIES)['reason'], 'ORDER_ASSIGNED_TWICE')


if __name__ == '__main__':
    unittest.main()
