"""Seven-dock bookings use the existing transactional order and resource ledger."""
import json
from datetime import datetime

from cost_social_fleet import canonical, duration_cost
from dynamic_booking import BookingLedger, STEPS
from .seven_baseline import TZ, check


class SevenLedger(BookingLedger):
    def __init__(self,path,origin,task):
        super().__init__(path)
        self.task=task
        self.epoch=datetime.fromisoformat(origin).timestamp()
        self.db.execute('CREATE TABLE IF NOT EXISTS equipment_close(task TEXT,trip TEXT,facts BLOB,PRIMARY KEY(task,trip))')

    def stamp(self,seconds):
        return datetime.fromtimestamp(self.epoch+seconds,TZ).isoformat()

    def windows(self,spans):
        return [[name,self.stamp(start),self.stamp(end)] for name,start,end in spans]

    def book(self,serial,lane,vehicle,batch,places,win,at,expected):
        request=dict(lane=lane,vehicle_type=vehicle['id'],requested_at=self.stamp(at),appointment=self.stamp(win['arrival']),
                     order_units={o['id']:[h['id'] for h in o['hus']] for o in batch},placements=places,
                     quote_cents=round(vehicle['freight']*100),expected_cents=expected,
                     windows=self.windows(win['spans']))
        return self.reserve(self.task,serial,request)

    def close_trip(self,row,rates):
        win=row['actual'];trip=row['booking_id']
        early=[span for span in win['spans'] if span[2]<=win['depart']]
        tail=[span for span in win['spans'] if span[2]>win['depart']]
        moments=(row['request'],win['arrival'],win['docked'],win['start'],win['loaded'],win['depart'])
        for name,at in zip(STEPS[1:],moments):
            self.advance(self.task,trip,name,self.stamp(at),self.windows(early) if name=='DEPARTED' else [])
        facts=canonical(dict(tail=tail,busy=win['busy'],operators=win['operators'],
                             equipment_cents=duration_cost(win['busy'],rates['forklift_rate_cents_per_hour'])))
        with self.write():
            old=self.db.execute('SELECT facts FROM equipment_close WHERE task=? AND trip=?',(self.task,trip)).fetchone()
            if old:
                check(old[0]==facts,'设备结算与原记录不一致')
                return
            self._allocate(self.task,trip,'ACTUAL',self.windows(tail))
            self.db.execute('INSERT INTO equipment_close VALUES(?,?,?)',(self.task,trip,facts))
            self.db.executemany('INSERT INTO charge VALUES(?,?,?,?)',[(self.task,trip,'forklift',json.loads(facts)['equipment_cents']),
                                                                      (self.task,trip,'labor',0)])

