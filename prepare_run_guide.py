"""Prepare the competition briefing using the saved run and the workbench model connection."""
import argparse
from pathlib import Path
from analysis_service import AnalysisService
from backend import Store
from warehouse import WarehouseStore
from run_explanation import report


def prepare(runtime,dataset,key):
    for name in ('showcase.sqlite3','warehouse.sqlite3'):
        if not (runtime/name).is_file():
            raise ValueError('未找到作业档案库')
    service=AnalysisService(Store(runtime/'showcase.sqlite3'),WarehouseStore(runtime/'warehouse.sqlite3'),None)
    return report(service,{'dataset_id':dataset,'key':key},prepare=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--runtime',type=Path,default=Path(__file__).resolve().parent/'runtime')
    parser.add_argument('--dataset',required=True)
    parser.add_argument('--key',required=True)
    args=parser.parse_args()
    result=prepare(args.runtime,args.dataset,args.key)
    if result['prepared']:
        print('模型润色已保存' if result['polished'] else '已核对文字，保留原稿')
    else:
        print('解读已保存，使用本地底稿的部分可重试润色')
    print(result['signature'])

