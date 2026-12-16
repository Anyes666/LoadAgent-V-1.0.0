"""Static architectural geometry for the LY-AUTO teaching model.

Coordinates are millimetres in a right-handed warehouse plan: east is +x,
south is +y, and z=0 is the loading-dock floor.  Each returned box contains
[centre_x, centre_y, bottom_z, width_x, depth_y, height_z, colour, group].

The layout is an original, hypothetical design.  It is not a survey of the
enterprise warehouse and should not be used as an engineering drawing.
Moving machinery and the equipment immediately around conveyors belong to the
caller, so the architecture deliberately leaves their working envelopes open.
"""


def architecture(scene, detail=False):
    """Build a cutaway cross-dock hall shared by the simulation renderers.

    The economical default is intended for AnyLogic.  ``detail=True`` adds
    architectural trim, fasteners, wall seams and additional floor markings.
    It does not change the structural dimensions or simulated travel paths.
    """
    g = scene["geom"]
    parts = []

    def box(x, y, z, width, depth, height, colour, group):
        row = [round(v) for v in (x, y, z, width, depth, height)]
        if min(row[3:]) <= 0:
            raise ValueError("Degenerate architectural box")
        parts.append(row + [int(colour, 16), group])

    def line(x0, y0, x1, y1, z, colour, width=65, group="paint"):
        if x0 != x1 and y0 != y1:
            raise ValueError("Plan markings must be axis aligned")
        box((x0 + x1) / 2, (y0 + y1) / 2, z,
            abs(x1 - x0) + width, abs(y1 - y0) + width, 5, colour, group)

    def rectangle(x0, y0, x1, y1, z, colour, width=65, group="paint"):
        line(x0, y0, x1, y0, z, colour, width, group)
        line(x1, y0, x1, y1, z, colour, width, group)
        line(x1, y1, x0, y1, z, colour, width, group)
        line(x0, y1, x0, y0, z, colour, width, group)

    steel = "344b58"
    dark = "263b49"
    steel_edge = "607987"
    concrete = "d5dddc"
    light = "f2f5ef"
    yellow = "efb23e"
    orange = "dc8735"
    teal = "157d76"

    # A thin visible floor rests on the dock-height slab.  The two approach
    # aprons are 1.1 m lower and meet the grade of the road vehicles.
    # Recessed levellers. Keep the grade at z=0, leave the rail wells open below the moving deck.
    box(36000, 36480, -1100, 72000, 71040, 1100, concrete, "floor")
    edge = 0
    for dock in sorted(g["dock"]):
        end = dock - 1500
        box((end + edge)/2, 480, -1100, end-edge, 960, 1100, concrete, "floor")
        box(dock, 480, -1100, 3000, 960, 877, concrete, "floor")
        box(dock, 728, -88, 3000, 464, 88, steel_edge, "floor")
        for sign in (-1, 1):
            box(dock + sign*1010, 480, -223, 206, 960, 58, steel, "bay")
        edge = dock + 1500
    box((72000 + edge)/2, 480, -1100, 72000-edge, 960, 1100, concrete, "floor")
    box(36000, -42500, -1400, 79000, 85000, 300, "7e9094", "yard")
    box(36000, 78500, -1400, 79000, 13000, 300, "91a09f", "yard")
    box(36000, -250, -1098, 72000, 500, 4, "5f747c", "yard")

    # Floor washes, all essentially flat.  Markings do not reserve resources.
    box(13300, 17800, 0, 16600, 11600, 3, "c5dcd6", "zone")
    box(13750, 42000, 0, 23000, 45000, 3, "d4dfdc", "zone")
    box(34900, 43500, 0, 24200, 41000, 3, "cbd7d5", "zone")
    box(59600, 36100, 0, 22300, 59600, 3, "c8dad5", "zone")
    box(40600, g["main"][1], 4, 41500, 2940, 5, "9aaca8", "zone")
    for dy in (-1470, 1470):
        line(19900, g["main"][1] + dy, 61300, g["main"][1] + dy,
             10, light, 75)
    for x in range(21000, 60501, 2000):
        line(x, g["main"][1], x + 760, g["main"][1], 12, "d8e7dd", 65)
    # Vertical traffic strips follow the two actual shuttle centrelines.
    for x in g["shuttle"]:
        for edge in (-1450, 1450):
            line(x + edge, 6300, x + edge, 65700, 10, light, 65)
    for x, y in g["cartHome"]:
        rectangle(x - 750, y - 760, x + 750, y + 760, 10, teal, 75)
        line(x - 550, y + 540, x + 550, y + 540, 12, "edf5f0", 65)

    # Traffic approach to the actual N6/N7 doors, including a fixed clearance
    # portal.  Lane boundaries stay outside the 2.45 m vehicle envelopes.
    for dock in g["dock"]:
        for side in (-1, 1):
            x = dock + side * 1870
            line(x, -79000, x, -1700, -1094, "ebefdf", 100)
            box(x, g["waitingY"], -1100, 240, 320, 4550, dark, "gate")
            box(x, g["waitingY"], -450, 270, 350, 600, yellow, "gate")
            box(x, g["waitingY"] - 230, 2600, 340, 145, 320, teal, "gate")
        box(dock, g["waitingY"], 3270, 3980, 320, 180, dark, "gate")
        box(dock, g["waitingY"] - 180, 3330, 1580, 38, 70, "6ed3bc", "gate")
        line(dock - 1420, g["waitingY"] + 900,
             dock + 1420, g["waitingY"] + 900, -1092, yellow, 110)
        for y in range(-75000, -34000, 4200):
            line(dock, y, dock, y + 1800, -1091, "c8d3ce", 70)
        # Door is 4 m wide and more than 3.2 m high.  Active shutter, bridge
        # and clamp are independent moving objects constructed by the caller.
        for side in (-1, 1):
            x = dock + side * 2200
            box(x, 0, 0, 220, 400, 3520, steel, "bay")
            box(x, -235, 0, 300, 220, 740, yellow, "bay")
            box(x + side * 60, -360, 0, 360, 180, 410, dark, "bay")
        box(dock, 0, 3430, 4620, 400, 260, steel, "bay")
        box(dock, 216, 3550, 2650, 45, 95, teal, "bay")
        # Floor bay marks align to the loading vehicle, without raising a lip.
        for side in (-1, 1):
            line(dock + side * 1510, 350, dock + side * 1510, 4300,
                 11, yellow, 75)
        line(dock - 1530, 4300, dock + 1530, 4300, 11, yellow, 75)

    # Low cutaway walls preserve a clear overall view into the operating hall.
    for x in (0, 72000):
        box(x, 36000, 0, 220, 72000, 1120, "9dafb2", "wall")
        for y in range(0, 72001, 9000):
            box(x, y, 0, 330, 330, 4500, steel, "hall")
            box(x, y, 0, 430, 430, 620, yellow, "hall")
        box(x, 36000, 4410, 300, 72000, 160, steel, "hall")
    # Closed façades have shallow relief, and the north face leaves both doors
    # clear.  The south wall has a broad opening into the receiving apron.
    for lo, hi in ((0, 56200), (60800, 65200), (69800, 72000)):
        box((lo + hi) / 2, 0, 0, hi - lo, 220, 1120, "a4b4b4", "wall")
    for lo, hi in ((0, 28500), (34500, 72000)):
        box((lo + hi) / 2, 72000, 0, hi - lo, 220, 1120, "a4b4b4", "wall")
    for x in (9000, 18000, 27000, 36000, 45000, 54000):
        box(x, 0, 0, 300, 300, 4200, steel, "hall")
    for x in (9000, 18000, 27000, 39000, 48000, 57000, 66000):
        box(x, 72000, 0, 300, 300, 4200, steel, "hall")
    # Retain only the perimeter roof line, so that the interior is inspectable
    # from above without hiding the cranes and the stock positions.
    box(28000, 0, 4200, 55800, 250, 180, steel, "hall")
    box(49500, 72000, 4200, 45000, 250, 180, steel, "hall")

    # Reference control booth, placed away from all working paths.  Windows are
    # deliberately opaque light panels because the common box format has no
    # alpha material.  Two separated south panels leave a 1.2 m doorway.
    bx, by = g["operatorDesk"]
    box(bx, by, 0, 4700, 3700, 90, "829b9b", "booth")
    for x in (bx - 2290, bx + 2290):
        box(x, by, 90, 120, 3700, 2600, "dbe5e0", "booth")
        box(x, by, 1050, 130, 2000, 1050, "87b9b8", "booth")
    box(bx, by - 1790, 90, 4700, 120, 2600, "dbe5e0", "booth")
    box(bx, by - 1790, 1050, 3150, 130, 1050, "87b9b8", "booth")
    for x in (bx - 1680, bx + 1680):
        box(x, by + 1790, 90, 1300, 120, 2600, "dbe5e0", "booth")
        box(x, by + 1780, 1020, 1040, 135, 1080, "87b9b8", "booth")
    box(bx, by + 1790, 2290, 4700, 120, 400, steel_edge, "booth")
    box(bx, by, 2690, 4820, 3820, 100, steel, "booth")
    box(bx, by - 900, 90, 2400, 620, 720, "6d8387", "booth")
    for dx in (-700, 0, 700):
        box(bx + dx, by - 1100, 810, 480, 75, 330, "27414c", "booth")
        box(bx + dx, by - 1055, 840, 410, 15, 245, "56b4a9", "booth")

    # Empty auxiliary shelving.  The nine open spans are clear of the central
    # AGV corridor, feeder lanes, overhead cranes and all moving equipment.
    for x in (26000, 33500, 41000):
        for y in (34000, 44500, 55000):
            for sx in (-1, 1):
                for sy in (-1, 1):
                    box(x + sx * 1100, y + sy * 3650, 0, 110, 110, 3900,
                        steel, "rack")
                    box(x + sx * 1100, y + sy * 3650, 0, 180, 180, 380,
                        yellow, "rack")
            for z in (260, 1500, 2740, 3820):
                for sx in (-1, 1):
                    box(x + sx * 1100, y, z, 100, 7400, 100, orange, "rack")
                for sy in (-1, 1):
                    box(x, y + sy * 3650, z, 2200, 100, 100, steel_edge, "rack")
            if detail:
                for z in (390, 1630, 2870):
                    for dy in (-2400, 0, 2400):
                        box(x, y + dy, z, 2200, 75, 45, "93a8a4", "rack")

    # Independent crane rails.  Only the static longitudinal rails and end
    # supports are here.  The bridge, trolley, hoist and jaws are animated.
    for left, right in g["stagingRails"]:
        for x in (left, right):
            box(x, 36350, 4840, 180, 59300, 90, steel, "rail")
            box(x, 36350, 4910, 90, 59300, 20, "a4b6b6", "rail")
            for y in (6700, 21600, 28600, 41100, 52900, 65900):
                box(x, y, 0, 170, 170, 4840, steel, "rail")
                box(x, y, 0, 270, 270, 280, yellow, "rail")
                box(x, y, 4690, 360, 360, 150, steel_edge, "rail")
                if detail:
                    for dz in (350, 900, 1450, 2000, 2550, 3100, 3650, 4200):
                        box(x, y, dz, 190, 190, 32, "67838c", "rail")

    # Four banks of seven individual fixed pallet rests per side.  Their top is
    # exactly z=220.  Paired pads sit beneath the pallet's transverse bottom
    # boards, leaving clearance for a forklift or side-fork approach.
    for x in g["slot"]:
        for start in g["slotY"]:
            for index in range(g["slotLimit"]):
                y = start + index * g["slotPitch"]
                rectangle(x - 610, y - 690, x + 610, y + 690,
                          11, "f1f4df", 45, "paint")
                # Each rail is 1100 mm long and only 115 mm wide in y.  The
                # 1.2 m pallet's end boards bear on these two raised rails.
                for dy in (-495, 495):
                    box(x, y + dy, 190, 1100, 115, 30, "829c9e", "stage")
                    for dx in (-415, 415):
                        box(x + dx, y + dy, 0, 115, 115, 190, steel, "stage")
                if detail:
                    for dx in (-415, 415):
                        for dy in (-495, 495):
                            box(x + dx, y + dy, 0, 190, 190, 14, "dba941", "stage")

    if detail:
        # Expansion joints and small reflectors enrich close views, while their
        # floor-level placement leaves all travel envelopes unobstructed.
        for x in range(6000, 72000, 6000):
            line(x, 200, x, 71800, 1, "bdcac8", 16, "floor_detail")
        for y in range(6000, 72000, 6000):
            line(200, y, 71800, y, 1, "bdcac8", 16, "floor_detail")
        for x in (0, 72000):
            for y in range(4500, 72000, 4500):
                box(x, y, 1160, 240, 1700, 55, "d1dcd6", "wall")
        for dock in g["dock"]:
            for side in (-1, 1):
                for y in range(-76000, -3500, 3000):
                    box(dock + side * 1870, y, -1090, 120, 260, 8,
                        "dce5d9", "paint")
        for x in (26000, 33500, 41000):
            for y in (34000, 44500, 55000):
                for dy in range(-3300, 3301, 1100):
                    box(x, y + dy, 3870, 2250, 40, 25, "abc0b9", "rack")

    return parts
