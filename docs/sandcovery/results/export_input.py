"""Reconstruct one synthetic input by batch + index. No remote actions."""
import argparse
import csv
import gzip
import hashlib
import json
from pathlib import Path
import sys

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parents[2]/'experiments/sandcovery'))
import synthetic


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('batch',choices=['pilot','sweep','guard','service'])
    cli.add_argument('index',type=int)
    cli.add_argument('--out',type=Path,help='Optional new JSON path')
    args=cli.parse_args()
    with gzip.open(HERE/(args.batch+'.csv.gz'),'rt',encoding='utf-8-sig',newline='') as src:
        row=next((r for r in csv.DictReader(src) if int(r['index'])==args.index),None)
    if not row:
        cli.error('该批次没有这个通过校验的编号，详见 excluded.csv 与结果表。')
    orders,design=synthetic.generate(args.index,study=args.batch=='service')
    synthetic.validate(orders)
    data=json.dumps(orders,ensure_ascii=False,allow_nan=False).encode()
    digest=hashlib.sha256(data).hexdigest()
    if digest!=row['data_hash'] or design['seed']!=int(row['seed']) or len(orders)!=int(row['orders']):
        raise ValueError('当前生成器未能恢复原样本，请使用相应批次的冻结源码核对。')
    if args.out:
        args.out.parent.mkdir(exist_ok=True,parents=True)
        with args.out.open('xb') as fp:
            fp.write(data)
    print(args.batch,args.index,len(orders),'orders',digest)


if __name__=='__main__':
    main()
