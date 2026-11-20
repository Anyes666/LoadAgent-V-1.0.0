"""Transactional booking ledger in a single simulation run directory."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import sqlite3

from cost_social_fleet import canonical, digest, stamp, waiting_cost

RULE = 'SOCIAL_DYNAMIC_V1'
STEPS = ('REQUESTED', 'ACCEPTED', 'ARRIVED', 'DOCKED', 'LOADING_STARTED', 'LOADING_COMPLETED', 'DEPARTED')
SCHEMA = '''
CREATE TABLE IF NOT EXISTS booking(task TEXT, trip TEXT, request BLOB NOT NULL, state TEXT NOT NULL, PRIMARY KEY(task,trip));
CREATE TABLE IF NOT EXISTS ownership(task TEXT, order_id TEXT, trip TEXT, units BLOB, PRIMARY KEY(task,order_id));
CREATE TABLE IF NOT EXISTS calendar(task TEXT, trip TEXT, kind TEXT, resource TEXT, start INTEGER, end INTEGER,
 CHECK(end>start), PRIMARY KEY(task,trip,kind,resource,start));
CREATE INDEX IF NOT EXISTS resource_window ON calendar(task,kind,resource,start,end);
CREATE TABLE IF NOT EXISTS event(task TEXT, trip TEXT, name TEXT, at INTEGER, details BLOB, PRIMARY KEY(task,trip,name));
CREATE TABLE IF NOT EXISTS charge(task TEXT, trip TEXT, component TEXT, cents INTEGER, PRIMARY KEY(task,trip,component));
'''


def instant(value):
    parsed = stamp(value)
    if parsed.microsecond:
        raise ValueError('时间精度为秒')
    return int(parsed.timestamp())


class BookingLedger:
    def __init__(self, path):
        self.db = sqlite3.connect(path, isolation_level=None, timeout=10)
        self.db.executescript(SCHEMA)

    @contextmanager
    def write(self):
        self.db.execute('BEGIN IMMEDIATE')
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def _allocate(self, task, trip, kind, windows):
        for resource, start, end in windows:
            start, end = instant(start), instant(end)
            if end <= start or not resource:
                raise ValueError('资源时段无效')
            if self.db.execute('SELECT 1 FROM calendar WHERE task=? AND kind=? AND resource=? AND start<? AND end>?',
                               (task,kind,resource,end,start)).fetchone():
                raise ValueError('资源冲突：'+resource)
            self.db.execute('INSERT INTO calendar VALUES(?,?,?,?,?,?)',(task,trip,kind,resource,start,end))

    def reserve(self, task, key, request):
        trip = 'TRIP-'+digest([task,RULE,key])[:24]
        raw = canonical(request)
        now = instant(request['requested_at'])
        if instant(request['appointment']) < now+1800:
            raise ValueError('约定到场不足30分钟')
        orders = request['order_units']
        if not task or not key or not request['lane'] or not request['vehicle_type'] or not orders or not request['windows']:
            raise ValueError('预约缺少任务、线路、订单或资源')
        if type(request['quote_cents']) is not int or request['quote_cents'] < 0:
            raise ValueError('报价必须是非负整数分')
        if not all(orders) or not all(isinstance(group,list) and group for group in orders.values()):
            raise ValueError('订单或装载单元为空')
        units = [unit for group in orders.values() for unit in group]
        if not all(units) or len(units)!=len(set(units)):
            raise ValueError('装载单元为空或重复')
        with self.write():
            previous = self.db.execute('SELECT request FROM booking WHERE task=? AND trip=?',(task,trip)).fetchone()
            if previous:
                if previous[0] != raw:
                    raise ValueError('重复预约与原请求不一致')
                return trip
            self.db.execute('INSERT INTO booking VALUES(?,?,?,?)',(task,trip,raw,STEPS[0]))
            for order, group in orders.items():
                if self.db.execute('SELECT 1 FROM ownership WHERE task=? AND order_id=?',(task,order)).fetchone():
                    raise ValueError('订单已锁定：'+order)
                self.db.execute('INSERT INTO ownership VALUES(?,?,?,?)',(task,order,trip,canonical(group)))
            self._allocate(task,trip,'PLAN',request['windows'])
            self.db.execute('INSERT INTO event VALUES(?,?,?,?,?)',(task,trip,STEPS[0],now,canonical([])))
        return trip

    def advance(self, task, trip, name, when, actual_windows=()):
        at = instant(when)
        details = canonical(actual_windows)
        with self.write():
            prior = self.db.execute('SELECT at,details FROM event WHERE task=? AND trip=? AND name=?',(task,trip,name)).fetchone()
            if prior:
                if prior != (at,details):
                    raise ValueError('重复事件与原记录不一致')
                return
            row = self.db.execute('SELECT request,state FROM booking WHERE task=? AND trip=?',(task,trip)).fetchone()
            if not row:
                raise ValueError('未知车次')
            request, state = json.loads(row[0]), row[1]
            latest = self.db.execute('SELECT MAX(at) FROM event WHERE task=? AND trip=?',(task,trip)).fetchone()[0]
            if at < latest:
                raise ValueError('车次事件时间倒退')
            if name == 'CANCELLED' and state in STEPS[:2] and not actual_windows:
                self.db.execute('DELETE FROM ownership WHERE task=? AND trip=?',(task,trip))
                self.db.execute("DELETE FROM calendar WHERE task=? AND trip=? AND kind='PLAN'",(task,trip))
            elif name not in STEPS[1:] or state != STEPS[STEPS.index(name)-1]:
                raise ValueError('车次事件顺序无效')
            if any(instant(end)>at for _,_,end in actual_windows):
                raise ValueError('实际占用不能记录未来时段')
            self._allocate(task,trip,'ACTUAL',actual_windows)
            if name == 'LOADING_STARTED':
                arrival = self.db.execute("SELECT at FROM event WHERE task=? AND trip=? AND name='ARRIVED'",(task,trip)).fetchone()[0]
                amount = waiting_cost(datetime.fromtimestamp(arrival,timezone.utc).isoformat(),when)['amount_cents']
                self.db.execute('INSERT INTO charge VALUES(?,?,?,?)',(task,trip,'vehicle_wait',amount))
            if name == 'DEPARTED':
                self.db.execute('INSERT INTO charge VALUES(?,?,?,?)',(task,trip,'transport',request['quote_cents']))
            self.db.execute('INSERT INTO event VALUES(?,?,?,?,?)',(task,trip,name,at,details))
            self.db.execute('UPDATE booking SET state=? WHERE task=? AND trip=?',(name,task,trip))
