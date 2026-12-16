"""Local machine parts shared by the native and browser warehouse scenes.

Each row is [x centre, y centre, z bottom, width, depth, height, sRGB, kind]
in millimetres. The axes are east, south and up. Cylinder kinds give the
axis of the cylinder. The motion controller owns the component poses and
the separate telescopes and suspension cables. Bodies, guide rails, forks,
seats and contact surfaces are retained in both levels of detail.
"""


STEEL = 0x374B5A
STEEL_DARK = 0x253946
STEEL_LIGHT = 0x7C939F
ALUMINIUM = 0xABBCC2
GALVANISED = 0xCBD5D6
TYRE = 0x202729
AMBER = 0xE9A641
AMBER_LIT = 0xFFD17B
ORANGE = 0xCA7131
TEAL = 0x168681
TEAL_DARK = 0x185453
GREEN_LIT = 0xADF1DD
LENS = 0x294354
BODY = 0xE5EBE8
RED = 0xBF5147
WHITE = 0xF3F5F0


class _Parts(list):
    def b(self, x, y, z, width, depth, height, rgb, kind="box"):
        # For odd dimensions, half-millimetre extents remain centred at x/y.
        self.append([x, y, z, width, depth, height, rgb, kind])

    def c(self, x, y, z, diameter, length, rgb, axis):
        width, depth, height = {
            "x": (length, diameter, diameter),
            "y": (diameter, length, diameter),
            "z": (diameter, diameter, length),
        }[axis]
        self.b(x, y, z, width, depth, height, rgb, axis)


def _cart(detail):
    body = _Parts()
    body.b(0, 0, 30, 594, 932, 74, STEEL_DARK)
    body.b(0, 0, 104, 614, 884, 36, TEAL)
    body.b(0, 0, 64, 656, 839, 26, TYRE)
    body.b(0, 0, 76, 638, 980, 21, TYRE)
    body.b(0, 0, 98, 632, 960, 17, TEAL_DARK)
    for x in (-150, 150):
        body.c(x, 0, 105, 122, 35, STEEL_LIGHT, "z")
        body.c(x, 0, 131, 88, 9, STEEL_DARK, "z")
    for side in (-1, 1):
        x = side * 271
        body.b(x, 0, 119, 50, 254, 21, STEEL_DARK)
        for y in (-314, 314):
            body.c(x, y, 0, 130, 105, TYRE, "x")
            body.c(x + side * 51, y, 29, 72, 3, STEEL_LIGHT, "x")
            body.c(x + side * 53, y, 45, 40, 3, STEEL, "x")
            if detail:
                for dy, dz in ((-49, 43), (49, 43), (-31, 16), (31, 16), (-31, 70), (31, 70)):
                    body.c(x + side * 37, y + dy, dz, 22, 36, 0x384240, "x")
        body.b(side * 314, 0, 100, 12, 160, 10, GREEN_LIT)
        body.b(side * 315, 0, 49, 11, 294, 15, ALUMINIUM)
    for direction in (-1, 1):
        y = direction * 466
        body.b(0, y, 107, 248, 32, 21, STEEL_DARK)
        body.b(0, y + direction * 14, 114, 161, 5, 8, LENS)
        for x in (-224, 224):
            body.b(x, y, 105, 94, 14, 13, AMBER_LIT)
    if detail:
        for y in range(-225, 226, 45):
            body.b(254, y, 136, 20, 12, 4, STEEL_DARK)
        body.b(-229, 0, 137, 44, 104, 3, ALUMINIUM)
        body.b(-229, 0, 139, 26, 58, 1, TEAL_DARK)

    deck = _Parts()
    deck.b(0, 0, -30, 670, 970, 24, STEEL_LIGHT)
    deck.b(0, 0, -6, 648, 945, 4, STEEL_DARK)
    # These three coplanar contact strips meet all three pallet bottom boards.
    for y, depth in ((-456, 56), (0, 150), (456, 56)):
        deck.b(0, y, -2, 628, depth, 2, TYRE)
    for x in (-150, 150):
        deck.c(x, 0, -30, 72, 12, ALUMINIUM, "z")
    return body, deck


def _forklift(detail):
    body = _Parts()
    body.b(0, 1530, 165, 1009, 1700, 98, STEEL_DARK)
    body.b(0, 1780, 263, 1004, 1114, 422, AMBER)
    body.b(0, 1808, 685, 950, 1045, 129, AMBER)
    body.b(0, 2192, 815, 791, 258, 168, STEEL_DARK)
    body.b(0, 2248, 267, 1040, 264, 134, TYRE)
    body.b(0, 2318, 423, 994, 90, 98, ORANGE)
    body.b(0, 1230, 263, 823, 470, 230, STEEL)
    body.b(0, 755, 194, 690, 208, 115, STEEL)
    for side in (-1, 1):
        body.b(side * 494, 1770, 421, 35, 822, 220, ORANGE)
        body.b(side * 496, 1770, 581, 21, 571, 26, GALVANISED)
        for y, diameter, tread in ((1035, 405, 124), (2117, 368, 112)):
            x = side * 455
            body.c(x, y, 0, diameter, tread, TYRE, "x")
            hub = side * (455 + tread // 2)
            body.c(hub, y, diameter // 2 - 96, 192, 4, STEEL_LIGHT, "x")
            body.c(hub, y, diameter // 2 - 54, 108, 6, STEEL, "x")
            if detail:
                for dy, dz in ((-65, 0), (65, 0), (0, -65), (0, 65)):
                    body.c(hub, y + dy, diameter // 2 + dz - 8, 16, 4, GALVANISED, "x")
        body.b(side * 371, 860, 202, 112, 163, 1768, STEEL_DARK)
        body.b(side * 371, 784, 236, 74, 18, 1734, STEEL_LIGHT)
        body.b(side * 296, 927, 273, 66, 112, 1540, STEEL)
        body.c(side * 296, 927, 670, 45, 1240, ALUMINIUM, "z")
        body.b(side * 378, 962, 183, 136, 324, 126, STEEL_DARK)
        body.b(side * 372, 940, 1947, 124, 170, 136, AMBER)
        body.b(side * 410, 2303, 643, 147, 60, 35, RED)
        body.b(side * 407, 1380, 741, 160, 124, 29, STEEL)
        body.b(side * 407, 1340, 768, 112, 45, 24, LENS)
    for z in (278, 1224, 1934):
        body.b(0, 922, z, 788, 114, 105, STEEL_DARK)
    body.b(0, 842, 2054, 899, 222, 106, AMBER)
    body.b(0, 744, 2100, 276, 58, 47, STEEL)
    body.b(0, 710, 2111, 176, 12, 27, LENS)
    body.c(0, 2192, 983, 124, 25, STEEL, "z")
    body.c(0, 2192, 1008, 102, 59, AMBER_LIT, "z")
    if detail:
        for y in range(1460, 2010, 52):
            for x in (-392, 392):
                body.b(x, y, 811, 146, 15, 5, STEEL_DARK)
        for x in range(-268, 269, 67):
            body.b(x, 2312, 821, 19, 16, 102, GALVANISED)
        body.b(498, 1578, 558, 12, 148, 120, STEEL)
        body.b(503, 1578, 571, 6, 72, 24, GREEN_LIT)

    # The guide attaches to the fixed mast in x and follows the fork height.
    # The fork backplate slides over two cross rails. Both retain overlap at
    # either 550 mm side-shift limit.
    guide = _Parts()
    for x in (-371, 371):
        guide.b(x, 799, 200, 121, 56, 510, STEEL)
        for z in (222, 625):
            guide.c(x, 812, z, 70, 113, STEEL_LIGHT, "x")
    guide.b(0, 773, 252, 1032, 83, 87, STEEL)
    guide.b(0, 773, 559, 1032, 83, 87, STEEL)
    for z in (270, 577):
        guide.b(0, 734, z, 1056, 24, 49, ALUMINIUM)
    guide.b(0, 766, 410, 634, 78, 81, STEEL_DARK)
    guide.b(0, 722, 427, 624, 24, 37, LENS)
    for x in (-464, 464):
        guide.b(x, 764, 238, 78, 93, 423, ORANGE)

    carriage = _Parts()
    for x in (-230, 230):
        carriage.b(x, 88, 67, 115, 1282, 48, STEEL_LIGHT)
        carriage.b(x, 665, 113, 115, 130, 535, STEEL_LIGHT)
        carriage.b(x, 652, 613, 156, 98, 49, STEEL_DARK)
        carriage.b(x, 701, 181, 146, 73, 470, STEEL_DARK)
        for z in (266, 573):
            carriage.b(x, 728, z, 155, 55, 56, STEEL)
    carriage.b(0, 660, 178, 713, 68, 104, AMBER)
    carriage.b(0, 668, 513, 713, 81, 103, AMBER)
    carriage.b(0, 685, 415, 660, 48, 61, STEEL_DARK)
    for x in (-163, 0, 163):
        carriage.b(x, 656, 276, 39, 68, 261, STEEL_DARK)
    if detail:
        for x in (-280, -179, 179, 280):
            for z in (225, 583):
                carriage.c(x, 622, z, 24, 9, GALVANISED, "y")
    return body, guide, carriage


def _bridge(origin_x, rails, detail):
    beam = _Parts()
    left, right = (x - origin_x for x in rails)
    span, centre = right - left, (left + right) // 2
    for y in (-265, 265):
        beam.b(centre, y, 128, span + 270, 250, 192, AMBER)
        beam.b(centre, y, 117, span + 215, 282, 29, ORANGE)
        beam.b(centre, y, 307, span + 270, 271, 53, AMBER)
        beam.b(centre, y, 348, span + 50, 37, 12, STEEL_DARK)
    for x in (left, right):
        beam.b(x, 0, 83, 330, 1100, 184, STEEL)
        beam.b(x, 0, 250, 390, 880, 61, AMBER)
        for y in (-376, 376):
            beam.c(x, y, 0, 242, 212, STEEL_DARK, "x")
            beam.c(x, y, 41, 160, 246, STEEL_LIGHT, "x")
        beam.c(x, 137, 90, 200, 455, STEEL_LIGHT, "x")
        beam.b(x, -543, 118, 295, 55, 103, TYRE)
        beam.b(x, 543, 118, 295, 55, 103, TYRE)
        beam.b(x, 264, 279, 190, 105, 31, ALUMINIUM)
    if detail:
        for x in range(left + 465, right - 460, 685):
            for y in (-402, 402):
                beam.b(x, y, 146, 57, 22, 164, ORANGE)
        for x in (left, right):
            for y in (-367, 367):
                beam.b(x, y, 302, 199, 35, 13, GALVANISED)
    return beam


def _trolley(detail):
    trolley = _Parts()
    trolley.b(0, 0, 104, 951, 650, 79, STEEL)
    for x in (-352, 352):
        for y in (-265, 265):
            trolley.c(x, y, 0, 176, 100, STEEL_DARK, "y")
            trolley.c(x, y, 34, 108, 119, STEEL_LIGHT, "y")
    for x in (-340, 340):
        for y in (-112, 112):
            trolley.b(x, y, 0, 85, 39, 113, STEEL_DARK)
    trolley.c(0, 0, 166, 220, 547, STEEL_LIGHT, "x")
    trolley.c(0, 0, 149, 254, 37, STEEL, "x")
    trolley.c(-323, 0, 164, 218, 154, TEAL_DARK, "x")
    trolley.c(-412, 0, 186, 174, 30, STEEL_LIGHT, "x")
    trolley.b(366, 0, 171, 210, 354, 221, TEAL)
    trolley.b(366, 0, 389, 218, 364, 31, STEEL_LIGHT)
    trolley.b(366, -179, 332, 102, 7, 18, GREEN_LIT)
    if detail:
        for x in range(-242, 244, 44):
            trolley.c(x, 0, 163, 226, 7, STEEL, "x")
        for x in range(282, 452, 24):
            trolley.b(x, 181, 217, 8, 5, 86, STEEL_DARK)
    return trolley


def _grapple(detail):
    head = _Parts()
    head.b(0, 0, 1810, 1824, 265, 137, STEEL)
    for y in (-143, 143):
        head.b(0, y, 1838, 1790, 37, 46, ALUMINIUM)
        head.b(0, y, 1878, 1795, 34, 28, STEEL_DARK)
    head.b(0, 0, 1909, 1761, 242, 28, AMBER)
    head.b(0, 0, 1936, 428, 258, 65, STEEL_DARK)
    for x in (-340, 340):
        for y in (-112, 112):
            head.b(x, y, 1947, 118, 74, 63, STEEL_LIGHT)
            head.c(x, y, 1978, 32, 77, STEEL_DARK, "y")
    head.b(0, -145, 1874, 263, 27, 47, TEAL)
    head.b(0, -160, 1886, 91, 8, 14, GREEN_LIT)
    for side in (-1, 1):
        head.b(831 * side, 0, 1822, 62, 284, 118, AMBER)
    if detail:
        for x in range(-741, 742, 114):
            for y in (-164, 164):
                head.c(x, y, 1835, 19, 13, GALVANISED, "y")

    jaws = []
    for direction in (1, -1):
        jaw = _Parts()
        for y in (-280, 280):
            jaw.b(0, y, 67, 60, 115, 1694, STEEL)
            jaw.b(direction * 127, y, 67, 254, 115, 48, STEEL_LIGHT)
            jaw.b(0, y, 150, 62, 115, 268, AMBER)
            jaw.b(0, y, 1072, 60, 138, 482, STEEL_DARK)
            jaw.b(0, y, 1550, 60, 121, 250, STEEL)
            if detail:
                for z in (542, 1035, 1428):
                    jaw.c(0, y, z, 24, 62, ALUMINIUM, "x")
        jaw.b(0, 0, 1758, 60, 677, 65, STEEL)
        jaw.b(0, 0, 1814, 82, 323, 58, STEEL_DARK)
        for y in (-145, 145):
            jaw.b(0, y, 1851, 115, 68, 67, AMBER)
            jaw.b(0, y, 1824, 82, 55, 33, STEEL_LIGHT)
        jaw.b(0, 0, 1734, 73, 160, 25, STEEL_LIGHT)
        jaws.append(jaw)
    return head, *jaws


def _platform(detail, recycled=False):
    deck = _Parts()
    wood = 0xBF995F
    base = 0x927245
    if recycled:
        wood, base = 0x3A6369, 0x29484C
    deck.b(0, 0, 115, 1000, 1200, 35, wood)
    for row in (-500, 0, 500):
        deck.b(0, row, 0, 1000, 140, 20, base)
        for x in (-416, 0, 416):
            deck.b(x, row, 20, 120, 140, 95, base)
    if detail:
        # Inlaid edge markings stay within the handling envelope.
        for x in (-425, -213, 0, 213, 425):
            for y in (-599, 599):
                deck.b(x, y, 117, 4, 2, 30, base)
        for x in (-499, 499):
            for y in (-516, -489, -9, 12, 483, 510):
                deck.b(x, y, 120, 2, 14, 26, base)
    return deck


def _truck(trip, detail):
    cargo = _Parts()
    length, width, _height = trip["box"]
    door_width, _door_height = trip["door"]
    cab_colour = BODY if trip["bay"] == 0 else 0xAFCDCA
    # Open section through the body for sightlines to cargo and forks.
    # The interior floor still spans the declared internal cargo width.
    cargo.b(0, -length // 2, -49, width, length, 49, 0x899DA4)
    cargo.b(0, -length // 2, -184, width + 129, length, 135, STEEL)
    cargo.b(0, -length + 28, 0, width + 107, 56, 1492, BODY)
    cargo.b(0, -length + 28, 1460, width + 140, 80, 122, ALUMINIUM)
    cargo.b(0, -170, -520, 2100, 120, 116, STEEL_DARK)
    for side in (-1, 1):
        x = side * (width // 2 + 31)
        cargo.b(x, -length // 2, 0, 62, length, 177, ALUMINIUM)
        cargo.b(x, -length // 2, 177, 65, length, 41, TEAL_DARK)
        cargo.b(side * 482, -length // 2, -379, 170, length - 370, 205, STEEL_DARK)
        jamb = side * (door_width // 2 + 49)
        cargo.b(jamb, -185, 0, 98, 67, 313, GALVANISED)
        cargo.b(jamb, -119, -294, 92, 125, 145, STEEL_DARK)
        cargo.b(jamb, -52, -263, 92, 10, 36, RED)
        cargo.b(jamb, -46, -266, 40, 4, 17, AMBER_LIT)
        cargo.b(side * 844, -170, -409, 124, 112, 231, STEEL_DARK)
        cargo.b(side * 995, -174, -519, 210, 125, 22, ALUMINIUM)
        cargo.b(x, -length + 97, 0, 75, 81, 1547, GALVANISED)
        if detail:
            for y in range(-length + 1300, -630, 1880):
                cargo.b(x, y, 16, 76, 88, 176, STEEL_LIGHT)
                cargo.b(x - side * 35, y, 106, 6, 49, 35, STEEL_DARK)
            for y in range(-length + 880, -690, 2230):
                cargo.b(x, y, -249, 22, 240, 38, ORANGE)
            for y in range(-length + 620, -270, 1130):
                cargo.b(x, y, 35, 64, 80, 23, GALVANISED)
    cargo.b(0, -93, -301, 256, 36, 96, BODY)
    cargo.b(0, -length // 2, -368, 749, min(1660, length - 600), 174, STEEL_LIGHT)
    cargo.c(0, -length + 2160, -687, 265, 940, STEEL_LIGHT, "x")

    # The wheel layout distinguishes the rigid trucks and the two trailers.
    rear_axles = [-length // 5]
    if length >= 9000:
        rear_axles.append(rear_axles[-1] - 1190)
    if length >= 13000:
        rear_axles.append(rear_axles[-1] - 1190)
        rear_axles.append(-length + 820)
    steer = -length - 1450
    for y in [steer, *rear_axles]:
        tyres = 920 if y == steer else 942
        cargo.c(0, y, -727, 197, 2050, STEEL, "x")
        for side in (-1, 1):
            x = side * 1049
            tread = 300 if y == steer else 368
            cargo.c(x, y, -1100, tyres, tread, TYRE, "x")
            rim_x = x + side * (tread // 2 - 3)
            cargo.c(rim_x, y, -1100 + tyres // 2 - 260, 520, 20, STEEL_LIGHT, "x")
            if detail:
                cargo.c(rim_x + side * 10, y, -1100 + tyres // 2 - 135, 270, 18, GALVANISED, "x")
                cargo.c(rim_x + side * 17, y, -1100 + tyres // 2 - 52, 104, 25, STEEL, "x")
                for dy, dz in ((0, -180), (0, 180), (-180, 0), (180, 0)):
                    cargo.c(rim_x + side * 12, y + dy, -1100 + tyres // 2 + dz - 15,
                            30, 12, GALVANISED, "x")
            # Square-profile wheel arches remain outside the tyre sweep.
            cargo.b(x, y, -152, tread + 50, tyres + 119, 38, STEEL_DARK)
    for x in (-621, 621):
        cargo.b(x, -length - 946, -260, 276, 2245, 127, STEEL)
    cargo.b(0, -length - 1050, -620, 1620, 2070, 480, STEEL_DARK)
    cargo.b(0, -length - 1050, -140, 2413, 2070, 882, cab_colour)
    cargo.b(0, -length - 1009, 742, 2302, 1944, 913, cab_colour)
    cargo.b(0, -length - 970, 1655, 2351, 2042, 166, cab_colour)
    cargo.b(0, -length - 958, 1821, 2044, 1740, 206, cab_colour)
    cargo.b(0, -length - 1993, 747, 2150, 55, 612, LENS)
    cargo.b(0, -length - 2021, 746, 36, 8, 613, STEEL)
    cargo.b(0, -length - 2025, -380, 2438, 202, 246, STEEL_DARK)
    cargo.b(0, -length - 2087, -97, 1193, 85, 536, STEEL)
    cargo.b(0, -length - 2130, 114, 705, 8, 104, ALUMINIUM)
    for side in (-1, 1):
        cargo.b(side * 1158, -length - 1321, 781, 27, 1081, 578, LENS)
        cargo.b(side * 1163, -length - 1347, 795, 20, 42, 511, STEEL)
        cargo.b(side * 1172, -length - 1069, 605, 25, 152, 29, STEEL_DARK)
        cargo.b(side * 966, -length - 2079, -81, 448, 55, 153, STEEL_DARK)
        cargo.b(side * 946, -length - 2107, -54, 345, 16, 63, WHITE)
        cargo.b(side * 1002, -length - 2107, 23, 295, 9, 25, AMBER_LIT)
        cargo.b(side * 1327, -length - 1875, 918, 275, 55, 51, STEEL_DARK)
        cargo.b(side * 1408, -length - 1875, 925, 106, 109, 234, STEEL_DARK)
        cargo.b(side * 1410, -length - 1820, 946, 86, 11, 187, GALVANISED)
        cargo.b(side * 1105, -length - 880, -506, 217, 200, 48, ALUMINIUM)
    if detail:
        for z in range(-63, 417, 44):
            cargo.b(0, -length - 2131, z, 1110, 10, 11, STEEL_DARK)
        for x in range(-940, 941, 141):
            cargo.b(x, -length - 2013, 758, 41, 11, 9, GALVANISED)
        cargo.b(0, -length - 825, 2009, 935, 574, 54, STEEL_LIGHT)
    return cargo


def machines(scene, detail=False):
    """Build two levels of detail from the same equipment and vehicle poses."""
    cart, deck = _cart(detail)
    fork, guide, carriage = _forklift(detail)
    head, left, right = _grapple(detail)
    geom = scene["geom"]
    parts = {
        "cart": cart, "deck": deck, "fork": fork, "liftGuide": guide,
        "carriage": carriage, "trolley": _trolley(detail),
        "head": head, "left": left, "right": right,
        "pallet": _platform(detail), "tray": _platform(detail, recycled=True),
    }
    for index, (x, rails) in enumerate(zip(geom["slot"], geom["stagingRails"], strict=True)):
        parts[f"beam{index}"] = _bridge(x, rails, detail)
    for trip in scene["trips"]:
        parts[f"truck_{trip['id']}"] = _truck(trip, detail)
    return parts
