"""Explicitly run and save an optional candidate against the verified input version."""
import hashlib
import json
import sqlite3
from tempfile import TemporaryDirectory
from pathlib import Path
from uuid import UUID

from cost_social_fleet import digest
from warehouse import canonical,sha
from run_management import RunManagement
from .seven_baseline import VERSION,check
from .seven_dispatch import simulate
from .seven_ledger import SevenLedger
from .seven_replay import project


def save(store,wstore,body):
    dataset=body['dataset_id']; mode=body['mode'];nonce=str(UUID(body['request_id']))
    check(mode in ('joint','baseline'),'无效策略')
    cfg=json.loads((Path(__file__).resolve().parents[1]/'reference/seven_dock_v11.json').read_text(encoding='utf8'))
    plan=store.get(dataset)
    check(plan['sha256']==cfg['input_sha256'],'仅支持已核验的四方向订单版本')
    key='RUN-7D11-'+digest([dataset,mode,'straight-entry-v2',nonce])[:15]
    with store.db() as db:
        prior=db.execute('SELECT id FROM run WHERE id=?',(key,)).fetchone()
        source=db.execute('SELECT content FROM import_file WHERE batch_id=? AND sha=?',(plan['batch_id'],cfg['input_sha256'])).fetchone()
    if prior:return {'id':key,'dataset_id':dataset}
    check(source and hashlib.sha256(source[0]).hexdigest()==cfg['input_sha256'],'原始装载单元文件不匹配')
    rows=json.loads(source[0])
    for o in rows:
        heavy=o['kg']>500*o['pieces']; bulky=round(o['m3'],8)>round(1.2*o['pieces'],8)
        o['exception']='WEIGHT_VOLUME' if heavy and bulky else 'WEIGHT' if heavy else 'VOLUME' if bulky else None
    frozen={k:cfg[k] for k in ('fleet','window','multiplier','tolerance')}
    ledger=SevenLedger(':memory:',cfg['origin'],mode)
    try:
        trace=simulate(rows,mode=mode,trace=True,ledger=ledger,**frozen)
        model=project(plan,rows,trace,frozen,cfg['origin'])
        with TemporaryDirectory(prefix='loadagent-bookings-') as tmp:
            target=Path(tmp)/'bookings.sqlite3'
            copy=sqlite3.connect(target)
            try:ledger.db.backup(copy)
            finally:copy.close()
            ledger_bytes=target.read_bytes()
    finally:ledger.db.close()
    snap=canonical(plan);input_sha=hashlib.sha256(snap.encode()).hexdigest()
    model.update(key=key,dataset_id=dataset,input_sha=input_sha,run_id=key)
    now=RunManagement.now();name='七月台 · '+('联合叫车' if mode=='joint' else '常规对照')
    with store.db() as db:
        db.execute('ATTACH DATABASE ? AS warehouse',(str(wstore.path),))
        db.execute('BEGIN IMMEDIATE')
        if not db.execute('SELECT 1 FROM run WHERE id=?',(key,)).fetchone():
            db.execute('CREATE TABLE IF NOT EXISTS seven_booking_archive(run_id TEXT PRIMARY KEY REFERENCES run(id) ON DELETE CASCADE, ledger BLOB NOT NULL)')
            db.execute('INSERT INTO run VALUES(?,?,?,?)',(key,dataset,'未开始',now))
            db.execute('INSERT INTO run_input_snapshot VALUES(?,?,?)',(key,input_sha,snap))
            db.execute('INSERT INTO run_management VALUES(?,?,?,?,?)',(key,name,'v1.1 配对仿真候选',None,now))
            db.execute('INSERT INTO seven_booking_archive VALUES(?,?)',(key,ledger_bytes))
            db.execute('INSERT INTO warehouse.simulation VALUES(?,?,?,?,?)',(key,dataset,input_sha,sha(model['params']),canonical(model)))
    return {'id':key,'dataset_id':dataset}

