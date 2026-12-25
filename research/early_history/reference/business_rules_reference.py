"""Independent deterministic rule reference; no product/solver imports or dispatch."""
from decimal import Decimal, ROUND_HALF_UP, ROUND_FLOOR
from datetime import datetime,timedelta
D=Decimal
CENT=D('0.01')
def number(value):
 if isinstance(value,bool):raise ValueError('boolean_is_not_number')
 x=D(str(value))
 if not x.is_finite():raise ValueError('finite_number_required')
 return x

def money(value):
 x=number(value)
 if x<0 or x!=x.quantize(CENT):raise ValueError('nonnegative_cent_amount_required')
 return x.quantize(CENT)

def deadline(scan):
 t=datetime.fromisoformat(scan) if isinstance(scan,str) else scan
 if not isinstance(t,datetime) or t.tzinfo is None:raise ValueError('aware_scan_timestamp_required')
 return t+timedelta(hours=48)

def simulated_quote(base,distance_km,*,special=False,urgent=False):
 """Designed simulation defaults, not learned enterprise pricing."""
 if not isinstance(special,bool) or not isinstance(urgent,bool):raise ValueError('flags_must_be_boolean')
 b=money(base)
 if not special and not urgent:return b
 if distance_km is None:raise ValueError('actual_destination_distance_required_for_band')
 km=number(distance_km)
 if km<0:raise ValueError('negative_distance')
 sr,ur=(D('.05'),D('.10')) if km<=800 else (D('.08'),D('.15')) if km<=1800 else (D('.10'),D('.20'))
 return (b*(D(1)+sr*special+ur*urgent)).quantize(CENT,rounding=ROUND_HALF_UP)

def allocate_freight(total,parts,parent_destination):
 """Allocate ONE parent order amount using preconfirmed nonnegative contribution scores.
 Each part: part_id, destination, score. Physical packing feasibility is NOT checked here.
 """
 amount=money(total)
 if not parent_destination or not parts:raise ValueError('destination_and_parts_required')
 ids=[str(p['part_id']) for p in parts]
 if len(set(ids))!=len(ids) or any(not s for s in ids):raise ValueError('part_ids_must_be_unique')
 if any(p['destination']!=parent_destination for p in parts):raise ValueError('different_actual_destination')
 scores=[number(p['score']) for p in parts]
 if any(x<=0 for x in scores):raise ValueError('positive_confirmed_scores_required')
 units=int(amount*100);denom=sum(scores)
 exact=[D(units)*x/denom for x in scores]
 floor=[int(x.to_integral_value(rounding=ROUND_FLOOR)) for x in exact]
 remaining=units-sum(floor)
 order=sorted(range(len(parts)),key=lambda i:(-(exact[i]-floor[i]),ids[i]))
 for i in order[:remaining]:floor[i]+=1
 result={ids[i]:D(floor[i])/100 for i in range(len(parts))}
 assert sum(result.values())==amount
 return result

def trip_gate(revenues,vehicle_cost,*,all_revenues_confirmed,cost_confirmed,safety_passed,deadline_exception_approved=False):
 """Reference accounting gate only, never an actual departure command."""
 if safety_passed is not True:return {'status':'SAFETY_NOT_PASSED','spread':None}
 if not all_revenues_confirmed or not cost_confirmed or vehicle_cost is None or not revenues or any(x is None for x in revenues):
  return {'status':'UNDETERMINED','spread':None}
 spread=sum((money(x) for x in revenues),D(0))-money(vehicle_cost)
 status='NORMAL_THRESHOLD_MET' if spread>=3000 else 'DEADLINE_EXCEPTION_RECORDED' if deadline_exception_approved else 'BELOW_THRESHOLD'
 return {'status':status,'spread':spread}
