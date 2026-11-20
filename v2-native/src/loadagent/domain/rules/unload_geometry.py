"""Rear-door straight extraction and upper-cargo dependency, in centimetres.

Bounds are (x0, x1, y0, y1, z0, z1); the rear door is X=0.
These conservative pair checks do not model manoeuvring paths or equipment.
"""

EPS = 1e-9


def unload_block_reason(early, late):
    """Return why a later-stop box obstructs an earlier-stop box, if any."""
    def overlap(axis):
        return min(early[axis + 1], late[axis + 1]) - max(early[axis], late[axis]) > EPS

    if overlap(2) and overlap(4) and late[1] <= early[0] + EPS:
        return "DOOR_BLOCK"
    if overlap(0) and overlap(2) and late[4] >= early[5] - EPS:
        return "UPPER_CARGO_DEPENDENCY"
    return None
