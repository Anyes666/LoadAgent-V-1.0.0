from dynamic_booking import BookingLedger
from dynamic_schedule import simulate, SITE


def demand(key, ready=0, n=1):
    return dict(id=key,route='L1',open=ready-60,ready=ready,hu_rule='ACCEPTED',
                hus=[dict(id=f'{key}-{index}',l=.8,w=.8,h=.8,kg=80,pieces=2) for index in range(n)])


def test_timer_without_arrivals_and_dual_snapshot(tmp_path):
    ledger=BookingLedger(tmp_path/'run.db')
    record=simulate(ledger,'run',[demand('A')],0,1,172801,site=SITE)
    assert [decision['action'] for decision in record['decisions']]==['WAIT','BOOK']
    assert record['decisions'][0]['wait_review']==record['decisions'][1]['at']
    assert record['cutoff']=={'A':'PENDING'} and record['terminal']=={'A':'ON_TIME'}
    assert len(record['trips'])==1
    assert ledger.db.execute('SELECT COUNT(*) FROM event').fetchone()==(7,)
    assert ledger.db.execute("SELECT COUNT(*) FROM calendar WHERE kind='ACTUAL'").fetchone()==(5,)
    ledger.db.close()


def test_same_lane_multiple_trips_and_whole_order_limit(tmp_path):
    ledger=BookingLedger(tmp_path/'run.db')
    rows=[demand(str(index),n=8) for index in range(6)]
    rows.append(dict(demand('oversize'),hu_rule='INDIVISIBLE_PIECE_OVER_HU_LIMIT'))
    result=simulate(ledger,'run',rows,0,86400,259200,site=SITE)
    assert len(result['trips'])>=2
    assert len({trip['request']['requested_at'] for trip in result['trips'].values()})==1
    loading=ledger.db.execute("SELECT trip,MIN(start),MAX(end) FROM calendar WHERE kind='ACTUAL' AND resource IN ('FL-02','FL-03') GROUP BY trip").fetchall()
    assert any(left[1]<right[2] and right[1]<left[2] for index,left in enumerate(loading) for right in loading[index+1:])
    assert result['terminal']['oversize']=='INDIVISIBLE_PIECE_OVER_HU_LIMIT'
    assert sum(state=='ON_TIME' for state in result['terminal'].values())==6
    assert ledger.db.execute('SELECT COUNT(*) FROM ownership').fetchone()==(6,)
    for kind in ('PLAN','ACTUAL'):
        assert not ledger.db.execute('SELECT 1 FROM calendar a JOIN calendar b ON a.rowid<b.rowid AND a.resource=b.resource AND a.kind=b.kind AND a.start<b.end AND b.start<a.end WHERE a.kind=?',(kind,)).fetchone()
    ledger.db.close()
