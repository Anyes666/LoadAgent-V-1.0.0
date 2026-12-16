"""Aggregate, bilingual-keyed research tables for the sealed input cohorts."""
from .archive import check
from .export import CARRIERS,ROLES,write_table

FAMILIES=('LONG','PANEL','COIL','ODD','BAG','DRUM','PALLET')
CARS=('RETURN','FLEET','MIX','TIER','FOUR','JOIN')


def cell(x):
    x=str(x)
    check(not any(part in x for part in ('|','\n','\r')),'unexpected Markdown')
    return x


def lines(rows):
    return '\n'.join('| '+' | '.join(map(cell,row))+' |' for row in rows)


def short(n):
    return f'{n:,.3f}'.rstrip('0').rstrip('.')


def secs(n):
    return f'{n/3600:,.2f}'


def mass_table(d):
    rows=[]
    for k in (*FAMILIES,'ALL'):
        r=d[k]
        rows.append([CARRIERS.get(k,'合计'),r['tickets'],r['units'],short(r['netG']/1000),
                      short(r['centralG']/1000),r['heavyMin'],r['heavyCentral'],r['heavyFixed']])
    return ('| 载具 | 票 | 单元 | 货重 kg | 中心皮重 kg | 附重高 0% | 附重高 50% | 附重高 100% |\n'
            '|---|---:|---:|---:|---:|---:|---:|---:|\n'+lines(rows))


def special(tickets):
    groups={k:set() for k in FAMILIES if k!='PALLET'}
    for row in tickets:
        if row['kind']!='FORM':
            continue
        for u in row['units']:
            t=u['times']
            fixed,pieces=divmod(t['FORM_PICK'],u['pieces'])
            check(pieces==0 and t['POSITION']==8,'fractional per-piece time')
            groups[u['carrier']].add((t['FORM_SETUP'],str(fixed)+'n',t['FORM_FIX'],
                  t['FORM_TRANSFER'],t['FORM_PRESENT'],t['FORM_LOAD']))
    check(all(len(g)==1 for g in groups.values()),'family time variation')
    return lines([CARRIERS[k],*next(iter(g))] for k,g in groups.items())


def tri(x):
    return ' / '.join([short(x[0]/1e9),short(x[1]/1e6),str(x[2])])


def display(s):
    return s['name']+' '+s['id']


def placeholders(summaries,diag,pairs,verified,resources,data,extension,folder):
    result={}
    s=summaries['RETURN']
    d=diag['RETURN']
    result['family']=mass_table(d['mass'])
    result['special']=special(data['variants']['return'])
    rows=[]
    for k in ('GUARD','TRIM','SCALE'):
        a=summaries[k]
        m=a['measures']
        rows.append([k,a['name'],short(m['tareG']/1000),f"{m['outerMm3']/1e9:.5f}",a['trips'],
                 a['snapshots'][-1]['shipped'],f"{m['declaredShare']:.3%}",f"{m['outerShare']:.3%}"])
    result['trim']=lines(rows)
    rows=[]
    for key,name in [('IN','收货区'),('WAIT','待核区'),('ISO','隔离区')]:
        r=s['areas'][key]
        q=verified['RETURN']['intake']['zones'][key]
        rows.append([name,tri(r['cap']),tri(r['peak']),q['queuedOrders'],q['queuedPeak'],secs(q['waitMaxS'])])
    result['zones']=lines(rows)
    roles=resources['RETURN']['fullOperations']['byRole']
    order=('RECV','RFID','REVIEW','PORTER','MOVER','EXPERT','ISOTECH','ISOMOVER','RETURNBAY',
           'BELT','DWS','CELL','MAG','ARM','LIFT','WRAP','PAD','AGV','GANTRY','TABLE','TECH','RIG',
           'SHUTTLE','STAGE','GATE','PARK','YARD','DOCK','FORK','INSPECTOR')
    check(set(order)==set(roles)==set(ROLES),'all roles')
    result['staff']=lines([ROLES[k],roles[k]['capacity'],secs(roles[k]['serviceS']) if k!='STAGE' else '—',
          secs(roles[k]['lockedS']),f"{roles[k]['lockedShare']:.2%}"] for k in order)
    result['matrix']=lines([display(x),x['control'] or '—',x['shipped'],x['trips'],x['snapshots'][-1]['shipped'],
          x['deadline']['A']['onTime'],x['deadline']['S']['onTime'],f"{x['deadline']['S']['pAll']:.2%}"]
           for x in summaries.values())
    rows=[]
    for k in CARS:
        row=summaries[k]
        ar=[0,248,0] if k=='RETURN' else [pairs[k][a] for a in ('earlier','equal','later')]
        check(sum(ar)==row['shipped']==s['shipped'],'pair mismatch')
        rows.append([k,*ar,secs(row['deadline']['S']['lead']['p95']),secs(row['vehicles']['cargoWaitS']['sum']),
                    f"{row['measures']['outerShare']:.2%}",f"{row['measures']['lengthShare']:.2%}"])
    result['pair']=lines(rows)
    rows=[]
    for key,name in [('network','全网'),('point','同点'),('family','同点同族'),('mix','同点有限混装')]:
        r=d['bounds'][key]
        rows.append([name,r['groupCount'],r['minVehicles'],*[r[b][v] for b in ('freightFen','netFreightFen')
                      for v in ('maxAtZero','ticketCountBound')]])
    result['ceilings']=lines(rows)
    result['area']=lines([k,str(r['floorMm2']/1e6),r['oneLayer'],r['palletPairsFree'],r['unlimitedPairs']]
                        for k,r in extension['vehicles'].items())
    write_table(folder/'08_放宽车内约束.csv',
        '车型 车底面积平方米 全单层车次下界 普通托自由双层车次下界 全自由双层车次下界 固定朝向无间隙一列下界 固定朝向两倍纵深下界 计七单元限制 分目的点 检验性质',
        ([k,r['floorMm2']/1e6,r['oneLayer'],r['palletPairsFree'],r['unlimitedPairs'],
            r['singleRowFree'],r['doubleRowFree'],False,False,'静态必要条件'] for k,r in extension['vehicles'].items()))
    result['links']='\n'.join('- ['+p.stem.replace('_','　')+'](tables/'+p.name+')' for p in sorted(folder.glob('*.csv')))
    return result
