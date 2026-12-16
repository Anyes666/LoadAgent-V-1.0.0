"""定序构造可证伪的搬运件假设。无货形测量值、无优化、无企业放行。"""
from collections import Counter
from math import prod
from .archive import DESIGN, check
from .strip import pack

BRANCHES = ('core','trace','check','generic','stretch')
HINTS = ('TEXTILE','CASE','COMPACT')
GROUPS = ('REMAINDER','GENERIC','SPECIAL','BULK_BAG','PALLET_WORD','CASE_WORD','OTHER_BAG')
RULE = DESIGN['carrier']


def div_up(x,y):
    return (x+y-1)//y


def parcel(volume, ratio, step=5):
    """Find the least module integer that does not lose any declared volume."""
    check(type(volume) is int and volume>0 and ratio in (1,2) and type(step) is int and step>0, 'parcel input')
    lo,hi=0,1
    while ratio*(hi*step)**3<volume:
        hi*=2
    while hi-lo>1:
        m=(lo+hi)//2
        if ratio*(m*step)**3>=volume:
            hi=m
        else:
            lo=m
    z=step*hi
    return [ratio*z,z,z]


def terms(total,n,first,count):
    average,rest=divmod(total,n)
    return average*count+min(count,max(0,rest-first+1))


def gate(b, tag, ref, branch):
    """A reason blocks the ordinary line. The empty code does not imply field certification."""
    check(branch in BRANCHES and tag['hard']==b['hard'] and tag['generic']==b['generic'],'classification')
    if b['hard'] or tag['redFlags']:
        return 'ISOLATE'
    if b['reason']!='UNRESOLVED':
        check(tag['group']=='OUTSIDE','unknown cohort')
        if b['generic']:
            return 'GENERIC'
        return b['reason']
    group=tag['group']
    check(group in GROUPS,'unclassified ticket')
    if group=='GENERIC':
        if branch!='generic':
            return group
        # Evidence stress only. Never waive risk or specific shape flags.
        if tag['hint']=='SHAPE':
            return 'SHAPE'
        return None
    if group!='REMAINDER':
        return group
    if tag['hint'] in ('AMBIGUOUS','SHAPE'):
        return tag['hint']
    check(tag['hint'] in HINTS+('OTHER',),'unknown cue')
    if branch=='core':
        return 'UNRESOLVED'
    if branch=='trace':
        if tag['hint'] not in HINTS:
            return 'NO_CUE'
        if ref!='IN_RANGE_BOTH':
            return 'REFERENCE'
    return None


def new_times(family,pieces):
    """Seconds, engineering assumptions. Position, transfer and loading are separate releases."""
    pick,seal,present,load = dict(TOTE=(12,8,24,21),LOOSE=(16,12,26,24),SKID=(15,5,38,5))[family]
    return dict(GAUGE=18+8*pieces, BUILD=24+pick*pieces, BIND=30+seal*pieces,
                DOLLY=60, POSITION=8, PRESENT=present, LOAD=40+load*pieces)


def construct(b,branch,rule=RULE):
    """One profile and one article sequence per ticket. Fail wholly on any unusable profile."""
    n,g,v=b['pieces'],b['weightG'],b['declaredMm3']
    check(all(type(q) is int and q>0 for q in (n,g,v)) and branch in BRANCHES, 'positive quantities')
    maxg=div_up(g,n)
    item=parcel(div_up(v,n),2 if branch=='stretch' else 1,rule['parcelSideMm'])
    x,y,z=item
    profile=dict(articleMm=item,maxPieceG=maxg,projectedFamily=None,netDensity=g*10**6/v)
    def reject(code):
        return [],code,profile
    if g<n or v<n:
        return reject('SUBGRAM')
    lo,hi=rule['densityKgM3']
    if not lo*v<=g*10**6<=hi*v:
        return reject('DENSITY')
    tote,loose,skid=(rule[k] for k in ('tote','loose','pallet'))
    nx=ny=1
    if n<=tote['groupPieces'] and maxg<=tote['netG'] and all(s<=a for s,a in zip(item,tote['inside'])):
        family='TOTE'
        cap=tote['layers']
        lift=rule['toteLiftMm']
    elif n<=loose['groupPieces'] and maxg<=loose['maxPieceG'] and max(item)<=loose['maxEdgeMm']:
        family='LOOSE'
        cap=min(loose['layers'],loose['maxColumnG']//maxg)
        lift=rule['looseLiftMm']
    else:
        family='SKID'
        profile['projectedFamily']=family
        if maxg>skid['maxPieceG']:
            return reject('HEAVY')
        gap=skid['gapMm']
        nx,ny=[(size-2*skid['edgeMm']+gap)//(piece+gap) for size,piece in zip(skid['outside'],[x,y])]
        if min(nx,ny)<1:
            return reject('OVERSIZE')
        layers=min(skid['layers'],(skid['maxHeightMm']-skid['baseMm']-skid['capMm'])//z,
                   1+skid['topLoadG']//maxg)
        cap=min(nx*ny*layers,skid['maxNetG']//maxg)
        lift=rule['palletLiftMm']
    check(cap>0,'zero group capacity')
    profile.update(projectedFamily=family,columnCap=cap,groupN=div_up(n,cap))
    required=n if family=='TOTE' else profile['groupN']
    if required>DESIGN['warehouse']['supplier'][family]:
        return reject('STOCK')
    units=[]
    for j,first in enumerate(range(1,n+1,cap),1):
        count=min(cap,n-first+1)
        grams=terms(g,n,first,count)
        volume=terms(v,n,first,count)
        nz=div_up(count,nx*ny)
        if family=='TOTE':
            a,d,h=tote['outside']
            outer=[a,d,h*nz]
            tare=tote['tareG']*count
        elif family=='LOOSE':
            pad=loose['lateralMm']*2
            outer=[x+pad,y+pad,z*nz+loose['baseMm']+loose['capMm']]
            tare=loose['tareG']
        else:
            outer=[*skid['outside'],skid['baseMm']+nz*z+skid['capMm']]
            tare=skid['tareG']
        units.append(dict(id=f"{b['id']}.{j}",pieces=count,first=first,last=first+count-1,carrier=family,
                          grossG=grams+tare,tareG=tare,netG=grams,declaredMm3=volume,articleMm=item,
                          mm=outer,grid=[nx,ny,nz],liftMm=lift,times=new_times(family,count),proof='CONDITIONAL'))
    return units,None,profile


def version(b,tag,ref,side,branch,truck):
    reason=gate(b,tag,ref,branch)
    hard=reason=='ISOLATE'
    check(side in ('A','B') and (hard or not b['flags']),'isolation or pool')
    profile=None
    units=[]
    new=b['reason']=='UNRESOLVED'
    if reason is None:
        if new:
            units,reason,profile=construct(b,branch)
        else:
            check(b['units'] and b['kind'] in ('AUTO','FORM'),'legacy unit')
            units=[dict(u,liftMm=105 if b['kind']=='AUTO' else 85) for u in b['units']]
        if units and pack(units,truck) is None:
            units=[]; reason='WHOLE'
    check(bool(reason)==(not units),'missing reason')
    result={k:b[k] for k in ('id','lane','stop','pieces','declaredMm3','weightG','flags','generic','intakeN')}
    result.update(kind='HOLD' if reason else ('NEW' if new else b['kind']),reason=reason,units=units,
                  scans=b['scans'][:1],hard=hard,reentry=bool(units and (new or b['reentry'])),side=side)
    return result,profile


def tally(rows):
    out=[b for b in rows if b['units']]
    units=[u for b in out for u in b['units']]
    values=lambda seq:dict(n=len(seq),**{k:sum(b[k] for b in seq) for k in ('pieces','weightG','declaredMm3')})
    return dict(total=values(rows),admit=values(out),kinds=Counter(b['kind'] for b in rows),
                carriers=Counter(b['units'][0]['carrier'] for b in out),
                reasons=Counter(b['reason'] for b in rows if b['reason']),
                reentry=sum(b['reentry'] for b in out), units=len(units),
                inventory=Counter({f:sum(u['pieces'] if f=='TOTE' else 1 for u in units if u['carrier']==f)
                    for f in sorted({u['carrier'] for u in units})}),
                tareG=sum(u['tareG'] for u in units),outerMm3=sum(prod(u['mm']) for u in units),
                aboveNet=sum(sum(u['tareG'] for u in b['units'])>b['weightG'] for b in out))
