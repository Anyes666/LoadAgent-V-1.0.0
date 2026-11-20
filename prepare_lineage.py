"""Copy verified, local lineage metadata for an explicit enterprise workbook."""
import argparse,json,hashlib
from pathlib import Path
from openpyxl import load_workbook
parser=argparse.ArgumentParser();parser.add_argument('candidate');parser.add_argument('reconciliation');args=parser.parse_args()
p=Path(args.candidate);r=Path(args.reconciliation)
wb=load_workbook(r,read_only=True);ws=wb['四线候选逐票对账'];rows=ws.iter_rows(values_only=True);headers=next(rows)
result={}
for values in rows:
    row=dict(zip(headers,values))
    if row['candidate_match_status']!='PASS': raise ValueError('血缘记录未通过')
    result[row['simulation_order_id']]={k:row[k] for k in ['source_file','source_sheet','source_row','original_arrival_time','candidate_arrival_time','candidate_match_status','source_record_token']}
out=Path(__file__).parent/'reference';out.mkdir(exist_ok=True)
(out/'verified_lineage.json').write_text(json.dumps({'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'audit_sha256':hashlib.sha256(r.read_bytes()).hexdigest(),'rows':result},ensure_ascii=False,default=str),encoding='utf-8')
print('Prepared verified local lineage:',len(result))
