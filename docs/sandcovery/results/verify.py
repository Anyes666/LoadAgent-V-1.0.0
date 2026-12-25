"""Read-only archive audit. No network, solver, account or cloud CLI needed."""
import csv
import gzip
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def require(condition, context):
    if not condition:
        raise ValueError(context)


def digest(path, reader=open):
    sha=hashlib.sha256()
    with reader(path,'rb') as f:
        for block in iter(lambda:f.read(1<<20),b''):
            sha.update(block)
    return sha.hexdigest()


def main():
    catalog=json.loads((HERE/'manifest.json').read_bytes())
    require(set(catalog)=={'pilot','sweep','guard','service'},'batch list')
    with (HERE/'excluded.csv').open(encoding='utf-8-sig') as f:
        excluded=list(csv.DictReader(f))
    merged={}
    jobs=0
    for batch,info in catalog.items():
        path=HERE/(batch+'.csv.gz')
        require(digest(path)==info['gzip_sha256'] and digest(path,gzip.open)==info['csv_sha256'],batch)
        require(digest(HERE/(batch+'.tar.gz'))==info['bundle_sha256'],batch)
        groups={}
        with gzip.open(path,'rt',encoding='utf-8-sig',newline='') as f:
            for r in csv.DictReader(f):
                i=int(r['index'])
                arm=r['arm']
                obs=(r['data_hash'],int(r['orders']))
                tag,seen=groups.setdefault(i,(obs,set()))
                require(tag==obs and arm not in seen and int(r['seed'])==202612240000+i,(batch,i))
                require(int(r['cost_cents'])==int(r['transport_cents'])+int(r['wait_cents']),(batch,i,arm))
                seen.add(arm)
        invalid={int(r['index']) for r in excluded if r['batch']==batch}
        require(len(invalid)==info['excluded'] and not invalid.intersection(groups),batch)
        require(len(groups)==info['valid'] and len(groups)*len(info['arms'])==info['jobs'],batch)
        require(sum(obs[1] for obs,seen in groups.values())==info['tickets'],batch)
        for i,(obs,seen) in groups.items():
            require(sorted(seen)==info['arms'],(batch,i))
            require(merged.setdefault(i,obs)==obs,(batch,i))
        jobs+=info['jobs']
        print(batch,info['valid'],info['tickets'],info['jobs'])
    require((len(merged),len({v[0] for v in merged.values()}),sum(v[1] for v in merged.values()),jobs,len(excluded))
            ==(48901,48901,33868243,238349,46),'totals')
    print('PASS',len(merged),'distinct inputs,',sum(v[1] for v in merged.values()),'tickets,',
          jobs-catalog['pilot']['jobs'],'main-batch strategy runs,',len(excluded),'excluded')


if __name__=='__main__':
    main()
