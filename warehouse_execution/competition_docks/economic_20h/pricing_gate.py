"""Economic admission of ready whole orders under the four-lane July reference tariff."""
from decimal import Decimal
from fleet import QUOTES

MODE = 'ECONOMIC_20H_V1'
HOURS = 20
MARGIN = 300000
TARGET = .50
# July 1–8 median observed truck charges, in cents. Fixed scenario quotes.
PRICES = {'兰州': 1020000, '哈尔滨': 810000, '沈阳于洪': 600000, '长春': 700000}


def freight_cents(order):
    return int(Decimal(str(order['revenue'])) * 100)


def decision(rows, route, now, *, truck, lead=0, wait_fee=0):
    if not rows:
        return ''
    if now + lead - min(o['ready'] for o in rows) >= HOURS * 3600:
        return 'AGED_SERVICE'
    fill = max(sum(o['kg'] for o in rows) / truck["max_kg"], sum(o['m3'] for o in rows) / truck["max_m3"])
    contribution = sum(map(freight_cents, rows)) - QUOTES[route][truck["type"]] - wait_fee
    return 'ECONOMICS_AND_CAPACITY' if fill >= TARGET and contribution >= MARGIN else ''
