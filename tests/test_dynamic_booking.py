from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Barrier

import pytest

from dynamic_booking import BookingLedger, STEPS


def clock(minutes):
    return (datetime.fromisoformat('2025-07-09T08:00:00+08:00')+timedelta(minutes=minutes)).isoformat()


def booking(order='O1', dock='D1', arrival=30):
    return dict(lane='L1', vehicle_type='V1', quote_cents=200000, requested_at=clock(0),
                appointment=clock(arrival), order_units={order:[order+'-HU']},
                windows=[[dock,clock(arrival),clock(arrival+40)]])


def test_same_lane_calendar_and_cancel(tmp_path):
    ledger = BookingLedger(tmp_path/'run.db')
    trip = ledger.reserve('run','one',booking())
    other = ledger.reserve('run','two',booking('O2','D2'))
    assert trip != other
    with pytest.raises(ValueError,match='资源冲突'):
        ledger.reserve('run','retry',booking('O3'))
    assert ledger.db.execute('SELECT COUNT(*) FROM booking').fetchone()==(2,)
    ledger.advance('run',trip,'CANCELLED',clock(1))
    assert ledger.reserve('run','three',booking()) != trip
    assert ledger.reserve('run','retry',booking('O3',arrival=70))
    with pytest.raises(ValueError,match='30分钟'):
        ledger.reserve('run','early',booking('O4',arrival=29))


def test_race(tmp_path):
    path = tmp_path/'race.db'
    barrier = Barrier(2)
    def compete(key):
        ledger = BookingLedger(path)
        try:
            barrier.wait(timeout=5)
            return ledger.reserve('run',key,booking(dock=key))
        except ValueError as error:
            assert '订单已锁定' in str(error)
            return None
        finally:
            ledger.db.close()
    with ThreadPoolExecutor(2) as pool:
        assert sum(bool(trip) for trip in pool.map(compete,['one','two']))==1


@pytest.mark.parametrize('minutes,cents',[(30,0),(31,200)])
def test_resume_and_settle(tmp_path, minutes, cents):
    path = tmp_path/'run.db'
    ledger = BookingLedger(path)
    trip = ledger.reserve('run','one',booking())
    for step, minute in zip(STEPS[1:], [1,30,31,30+minutes,70,71]):
        ledger.advance('run',trip,step,clock(minute))
        ledger.db.close()
        ledger = BookingLedger(path)
        ledger.advance('run',trip,step,clock(minute))
    assert ledger.reserve('run','one',booking())==trip
    assert dict(ledger.db.execute('SELECT component,cents FROM charge'))=={'vehicle_wait':cents,'transport':200000}
    with pytest.raises(ValueError,match='顺序'):
        ledger.advance('run',trip,'CANCELLED',clock(72))
    with pytest.raises(ValueError,match='锁定'):
        ledger.reserve('run','two',booking(dock='D2'))
    ledger.db.close()
