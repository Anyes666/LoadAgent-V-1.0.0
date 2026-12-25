"""Install version-checked experimental hooks into a private copy of the pinned engine."""
import shutil
from pathlib import Path

HERE=Path(__file__).resolve().parent

def edit(p,changes):
    code=p.read_text(encoding='utf-8')
    for before,after in changes:
        if code.count(before)!=1:raise RuntimeError(f'{p.name}: missing or ambiguous hook {before!r}')
        code=code.replace(before,after)
    p.write_text(code,encoding='utf-8')
def prepare(run):
    engine=run/'trial_engine'
    shutil.copytree(run/'base_engine',engine)
    shutil.copy2(HERE/'policies.py',engine/'factor_policy.py')
    edit(engine/'shared_sim.py',[
      ('class World:', 'import factor_policy as factor\n\nclass World:'),
      ('self.start_wall = time.monotonic()', '''self.start_wall = time.monotonic()
        self.look_cache = {}
        self.branch_used = set()
        self.pending_offer = None
        self.reservations = factor.Reservations()
        self.writers['factor'] = (self.out/'factor.jsonl').open('x',encoding='utf-8')'''),
      ('ready=list(self.ready[route].values())\n            offers=', '''ready=list(self.ready[route].values())
            if factor.active('C'):
                ready=self.reservations.available(ready)
                vehicles=[v for v in vehicles if v['status']=='MARKET']
                if not ready or not vehicles:continue
            self.pending_offer=None
            offers='''),
      ('_,v,candidate_ids,trial=offers[0]', '''offers=factor.booking_offers(self,route,offers,ready)
            _,v,candidate_ids,trial=offers[0]'''),
      ('oldest = self.rank(route)[0][0]\n            disclosed_count = len(self.ready[route])\n            disclosed_hus = sum(len(o[\'hus\']) for o in self.ready[route].values())', '''oldest=min(o['ready'] for o in ready)
            disclosed_count=len(ready)
            disclosed_hus=sum(len(o['hus']) for o in ready)'''),
      ("            self.event('CALLED',vehicle_id=v['id']",'''            if factor.active('C'):
                self.reservations.book((v['id'],v['cycle']),candidate_ids)
                self.log('factor',dict(kind='C_BOOK',vehicle=v['id'],cycle=v['cycle'],ids=candidate_ids))
            if self.pending_offer and self.pending_offer[0]==route:
                _,alts,branchable=self.pending_offer
                first=branchable and route not in self.branch_used
                if first:self.branch_used.add(route)
                self.log('factor',dict(kind='A_BOOK',route=route,vid=v['id'],first_branch=first,alternatives=alts,ready_ids=[o['id'] for o in ready]))
            self.event('CALLED',vehicle_id=v['id']'''),
      ("obs=dict(now=self.t,end=self.end,route=route,ready=actual,forecasts=forecast,",'''obs=dict(now=self.t,end=self.end,route=route,ready=actual,forecasts=forecast,
                 reserved_elsewhere=[o['id'] for o in actual if self.reservations.owner.get(o['id'],(v['id'],v['cycle']))!=(v['id'],v['cycle'])],'''),
      ("        v.update(status='LOADING',trip_id=tid)",'''        if factor.active('C'):
            released=self.reservations.finish((v['id'],v['cycle']),ids)
            self.log('factor',dict(kind='C_CONFIRM',vehicle=v['id'],cycle=v['cycle'],actual=ids,released=released,trip=tid))
        v.update(status='LOADING',trip_id=tid)'''),
      ("write_json(out/'config.json',config)",'''config.update(experiment_factors=factor.FLAGS,forced_branch=factor.FORCE,
            experiment_booking='A compares current offers at procurement; committed yard arbitration retains FIFO priority',
            b_extra_trials=8, b_removed_max=1,b_inserted_max=2)
        write_json(out/'config.json',config)''')])
    edit(engine/'s1_policy.py',[('rows = sorted(obs["ready"],','rows = sorted((o for o in obs["ready"] if o["id"] not in obs.get("reserved_elsewhere", ())),')])
    edit(engine/'freight_selection.py',[
      ("    ready=world.ready[route]",'''    import factor_policy as factor
    ready=world.ready[route]
    if factor.active('C'):
        ready={o['id']:o for o in world.reservations.available(ready.values(),(v['id'],v['cycle']))}'''),
      ("    world.log('topups'",'''    best_ids,best_placements=factor.repair(world,route,v,decision,ids,best_ids,best_placements,ready,limit,reserve_cents,rejected)
    world.log('topups' ''')])
    # Only the changed membership policy is generalized. Geometry, order existence,
    # revenue reserve, time gates, service, waits, ledger and resource checks stay active.
    edit(engine/'economic_check.py',[
      ("    require(top['base_ids'] == base and set(base) <= set(chosen) <= set(available)",'''    import os
    removed=set(base)-set(chosen)
    inserted=set(chosen)-set(base)
    oldest=min(base,key=lambda i:(orders[i]['ready'],i))
    swap_ok=('B' in os.environ.get('LA_FACTORS','') and len(removed)<=1 and oldest not in removed
             and all(now-orders[i]['ready']<43200 for i in removed) and inserted)
    require(top['base_ids'] == base and (not removed or swap_ok) and set(chosen) <= set(available)''')])
    edit(engine/'independent_check.py',[
      ('    cursor=0\n    public_vehicles=',"    cursor=0\n    reservation_owner={}\n    public_vehicles="),
      ('            vid=e.get("vehicle_id")\n            if unlimited', '''            vid=e.get("vehicle_id")
            if 'C' in __import__('os').environ.get('LA_FACTORS',''):
                if e['kind']=='CALLED':
                    reservation_owner.update(dict.fromkeys(e['booking_order_ids'],vid))
                elif e['kind']=='START_LOADING':
                    reservation_owner={i:owner for i,owner in reservation_owner.items() if owner!=vid}
            if unlimited'''),
      ("require(sorted(o['id'] for o in route_queue)==topups[did]['available_ids']",'''require(sorted(o['id'] for o in route_queue if reservation_owner.get(o['id'],d['vehicle_id'])==d['vehicle_id'])==topups[did]['available_ids']'''),
      ('    actual_placed_n=0','    reserved_by={}\n    actual_placed_n=0'),
      ('                oldest=min(o["ready"] for o in ready_rows)', '''                if 'C' in conf.get('experiment_factors',''):
                    ready_rows=[o for o in ready_rows if o['id'] not in reserved_by]
                    booking=e['booking_order_ids']
                    require(all(i not in reserved_by for i in booking),'duplicate_reservation')
                    reserved_by.update(dict.fromkeys(booking,vid))
                oldest=min(o["ready"] for o in ready_rows)'''),
      ('                require(not tr and ids and len(ids)==len(set(ids))', '''                if 'C' in conf.get('experiment_factors',''):
                    require(all(reserved_by.get(i,vid)==vid for i in ids),'other_vehicle_reserved_ticket')
                    reserved_by={i:owner for i,owner in reserved_by.items() if owner!=vid}
                require(not tr and ids and len(ids)==len(set(ids))''')])
    return engine
