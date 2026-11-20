"""Geometry admission for the two loaders and the shared feeder route."""

from math import cos, hypot, pi, sin

from shapely import affinity
from shapely.geometry import LineString, box
from shapely.ops import unary_union

from .admission import loader_path, require, seconds, sweep, validate_fixture

CORRIDOR = "CONFLICT:SPINE-B2-DOCKS"
HUB = "SAFE:FL-01-HUB"


def moving_poses(route):
    return [(a, b, yaw * pi / 180) for a, b, yaw, _ in route["poses"]]


def sweep_envelope(parts, poses, clearance):
    envelopes = []
    for shape in parts.values():
        for a, b, yaw in poses:
            rotated = affinity.rotate(shape, yaw, origin=(0, 0), use_radians=True)
            at_start = affinity.translate(rotated, *a)
            at_end = affinity.translate(rotated, *b)
            envelopes.append(at_start.union(at_end).convex_hull.buffer(clearance))
    return unary_union(envelopes)


def north_loader(design):
    layout, equipment = design["layout"], design["equipment"]
    bx, bz = layout["b2_xz"]
    reach = equipment["load_center_reach_m"]
    radius = equipment["centerline_turn_radius_m"]
    turnaround = (layout["spine_x"], bz)
    pickup = (bx - reach, bz)
    stop = (39.75 - reach, 18.0)
    angle_step = pi / (2 * equipment["quarter_turn_subdivisions"])
    turn_x = turnaround[0] + radius
    first_end = (turn_x, bz + radius)
    second_start = (turn_x, stop[1] - radius)

    def arc(start, reverse):
        for index in range(equipment["quarter_turn_subdivisions"] + 1):
            angle = index * angle_step
            if reverse:
                point = (start[0] + radius * (1 - cos(angle)), start[1] + radius * sin(angle))
                yield (point, point, pi / 2 - angle)
            else:
                point = (start[0] + radius * sin(angle), start[1] + radius * (1 - cos(angle)))
                yield (point, point, angle)

    second_end = (turn_x + radius, stop[1])
    first_leg = list(arc(turnaround, False))
    last_leg = list(arc(second_start, True))
    width, depth, _ = layout["carrier"]["lwh_m"]
    guard = (radius + hypot(reach + depth / 2, width / 2)) * angle_step / 2
    return {
        "device": "FL-03", "dock": 7, "basis": "SIMULATION",
        "safe_wait_xz": stop, "pickup_base_xz": pickup, "handoff_base_xz": stop,
        "handoff_cargo_xz": (39.75, stop[1]),
        "carrier_support_xz": [39.05, 16.63, 40.45, 19.37],
        "turn_radius_m": radius, "travel_clearance_m": equipment["travel_clearance_m"],
        "arc_sample_guard_m": guard,
        "pickup_path_m": pickup[0] - turnaround[0],
        "handoff_path_m": pi * radius + second_start[1] - first_end[1] + stop[0] - second_end[0],
        "pickup_path": [(turnaround, pickup, 0)],
        "handoff_path": [*first_leg, (first_end, second_start, pi / 2), *last_leg, (second_end, stop, 0)],
        "handoff_contact_y": 1.23, "vehicle_floor_y": 1.35,
        "transfer": "Fixed low-profile dock interface, without forklift entry into the vehicle.",
    }


def preflight_dual(scenario, p0, *, additional_pieces=()):
    design, _, paths, _ = p0
    vehicles = scenario["vehicles"]
    pieces = scenario["pieces"]
    require(len(vehicles) == 2 and {v["dock"] for v in vehicles} == {1, 7} and
            len({v["id"] for v in vehicles}) == 2, "DUAL_DOCKS_REQUIRED")
    require(len(pieces) == 8 and len({p["id"] for p in pieces}) == 8 and
            len({p["order"] for p in pieces}) == 4 and
            len({p["slot"] for p in pieces}) == 8, "DUAL_FIXTURE_CARDINALITY")
    slots = None
    for vehicle in vehicles:
        own = [p for p in pieces if p["vehicle"] == vehicle["id"]]
        require(len(own) == 4 and len({p["order"] for p in own}) == 2 and
                all(sum(other["order"] == p["order"] for other in own) == 2 and
                    all(other["vehicle"] == p["vehicle"] for other in pieces if other["order"] == p["order"])
                    for p in own), "WHOLE_ORDER_BINDING")
        slots = validate_fixture({**scenario, "vehicle": vehicle, "pieces": own}, p0, vehicle["dock"])

    delay = scenario["delay"]
    require(type(delay["seconds"]) is int and delay["seconds"] > 0 and
            any(p["id"] == delay["piece"] and any(v["dock"] == 7 and v["id"] == p["vehicle"]
                                               for v in vehicles) for p in pieces), "INVALID_FL03_DELAY")
    layout, equipment = design["layout"], design["equipment"]
    width, depth, _ = layout["carrier"]["lwh_m"]
    reach = equipment["load_center_reach_m"]
    clearance = equipment["travel_clearance_m"]
    floor = box(*layout["working_floor_xz"])
    chassis = {
        "chassis": box(*equipment["chassis_local_bounds_forward_lateral"]),
        "fork-left": box(1.05, -.385, 2.50, -.255),
        "fork-right": box(1.05, .255, 2.50, .385),
    }
    loaded = {**chassis, "carrier": box(reach - depth / 2, -width / 2, reach + depth / 2, width / 2)}
    obstacles = {key: box(*value) for key, value in layout["fixed_obstacles"].items()}
    rack_width, rack_depth = layout["bay_outer_xz_m"]
    for row, z in enumerate(layout["rows_z"], 1):
        for col in range(layout["columns"]):
            x = layout["first_x"] - col * layout["pitch_x"]
            obstacles[f"R{row:02d}-B{col+1:02d}"] = box(
                x - rack_width / 2, z - rack_depth / 2, x + rack_width / 2, z + rack_depth / 2)

    south = loader_path(design, paths, slots, pieces)
    north = north_loader(design)
    loaders = {1: south, 7: north}
    # After transfer each device waits at its own bay, facing its dock.
    parked = {}
    for dock, route in loaders.items():
        stop = route["handoff_base_xz"]
        route["safe_wait_xz"] = stop
        route["safe_wait_id"] = f"SAFE:DOCK-{dock}"
        route["device_capability"] = {
            "max_gross_kg": scenario["equipment"]["loader_max_gross_kg"],
            "max_lift_m": scenario["equipment"]["loader_lift_max_m"],
            "roles": ["B2 pickup", "dock transfer"],
        }
        pose = [(stop, stop, 0)]
        parked[dock] = sweep_envelope(loaded, pose, clearance)
        # Keep the full docked carrier clear, including while another device works.
        other_stop = loaders[7 if dock == 1 else 1]["handoff_base_xz"]
        require(not parked[dock].intersects(sweep_envelope(loaded, [(other_stop, other_stop, 0)], clearance)),
                "PARKED_LOADERS_OVERLAP")

    feeder_parked = sweep_envelope(chassis, [(paths["hub_xz"], paths["hub_xz"], pi / 2)], clearance)
    envelopes = {}
    feeder_routes = {"receiving": paths["receiving"], "b2": paths["b2"]}
    feeder_routes.update({slots[p["slot"]]["bay"]: paths["bays"][slots[p["slot"]]["bay"]] for p in (*pieces, *additional_pieces)})
    for name, route in feeder_routes.items():
        sweep(loaded, moving_poses(route), floor, {"FL-02 dock wait": parked[1], "FL-03 dock wait": parked[7]},
              clearance, .06)
    envelopes["FL-01"] = sweep_envelope(loaded, moving_poses(paths["b2"]), clearance + .06)
    vehicles_by_id = {vehicle["id"]: vehicle for vehicle in vehicles}
    for dock, route in loaders.items():
        occupied = {**obstacles, "FL-01 hub": feeder_parked, "other dock wait": parked[7 if dock == 1 else 1]}
        support = box(*route["carrier_support_xz"])
        target_x, target_z = route["handoff_cargo_xz"]
        carrier = box(target_x - depth / 2, target_z - width / 2, target_x + depth / 2, target_z + width / 2)
        require(support.covers(carrier.buffer(clearance)), "INSUFFICIENT_DOCK_SUPPORT")
        arc_poses = [pose for pose in route["handoff_path"][:-1] if pose[0] == pose[1]]
        line_poses = [pose for pose in route["handoff_path"][:-1] if pose[0] != pose[1]]
        sweep(loaded, route["pickup_path"] + line_poses, floor, occupied, clearance)
        sweep(loaded, arc_poses, floor, occupied, clearance, route["arc_sample_guard_m"])
        last_leg = route["handoff_path"][-1:]
        sweep({"chassis": chassis["chassis"]}, last_leg, floor, occupied, clearance)
        sweep(loaded, last_leg, floor.union(support), occupied, clearance)
        for piece in pieces:
            vehicle = vehicles_by_id[piece["vehicle"]]
            if vehicle["dock"] == dock:
                length, width_piece, height = piece["size_m"]
                _, door_width, door_height = vehicle["inner_m"]
                require(length <= depth and width_piece + .20 <= min(2.40, door_width)
                        and height + .15 <= min(2.40, door_height), "DOCK_TRANSFER_ENVELOPE_EXCEEDED")
        envelopes[route["device"]] = sweep_envelope(loaded, route["pickup_path"] + route["handoff_path"], clearance)
        route["checks"] = ["empty reverse approach and B2 pickup", "loaded reverse from B2",
                           "loaded delivery and turning", "safe dock and hub separation", "dock support",
                           "piece gross load, lift and door envelope"]

    pairs = [("FL-01", "FL-02"), ("FL-01", "FL-03"), ("FL-02", "FL-03")]
    overlap = {f"{a}/{b}": round(envelopes[a].intersection(envelopes[b]).area, 3) for a, b in pairs}
    require(all(area > 0 for area in overlap.values()), "CONFLICT_SCENARIO_MISSING")
    feeder_arc = [a for a, b, _, _ in paths["b2"]["poses"] if a == b]
    north_arc = [a for a, b, _ in north["handoff_path"][:equipment["quarter_turn_subdivisions"] + 1]]
    crossing = LineString(feeder_arc).intersection(LineString(north_arc))
    feeder_straight = paths["b2"]["poses"][-1]
    opposite = LineString(feeder_straight[:2]).intersection(LineString(north["pickup_path"][0][:2]))
    require(crossing.geom_type == "Point" and not crossing.is_empty and opposite.length > 0,
            "OPPOSING_OR_CROSSING_ROUTE_MISSING")
    stop_x = north["pickup_base_xz"][0] - 1.0
    stop_z = north["pickup_base_xz"][1]
    delay_pose = [((stop_x, stop_z), (stop_x, stop_z), 0)]
    sweep(loaded, delay_pose, floor, {**obstacles, "FL-02 dock wait": parked[1], "FL-01 hub": feeder_parked},
          clearance)
    return slots, {
        "basis": "SIMULATION", "loaders": loaders, "delay_pose_xz": [stop_x, stop_z],
        "conflict_group": CORRIDOR, "pairwise_swept_overlap_m2": overlap,
        "opposing_centerline_xz": list(opposite.coords),
        "fl01_fl03_crossing_xz": [crossing.x, crossing.y],
        "feeder_capability": {"device": "FL-01", "max_gross_kg": equipment["modeled_payload_kg"],
                              "max_lift_m": equipment["modeled_lift_max_m"],
                              "roles": ["receiving", "putaway", "rack pick", "B2 feed"]},
        "safe_wait_points": {HUB: paths["hub_xz"], **{r["safe_wait_id"]: r["safe_wait_xz"] for r in loaders.values()}},
        "segment_groups": {**{f"FL-01/{name}": CORRIDOR for name in feeder_routes},
                           **{f"{r['device']}/{leg}": CORRIDOR for r in loaders.values()
                              for leg in ("empty-approach", "B2", "loaded-reverse", "dock-approach")}},
    }
