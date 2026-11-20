"""Dataset lifecycle, original uploads and explicit, backed-up cascade deletion."""
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from pathlib import Path
import hashlib,json,re,shutil,sqlite3,stat,uuid
from run_management import RunManagementError


class DatasetError(RunManagementError):
    def __init__(self,message,*,dataset_ids=(),code='DATASET_CONFLICT',status=409,run_ids=()):
        super().__init__(message,code=code,status=status,run_ids=run_ids)
        self.dataset_ids=list(dataset_ids)


def dataset_states(store):
    with store.db() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='dataset_management'").fetchone():return {}
        return {r['dataset_id']:dict(r) for r in db.execute('SELECT * FROM dataset_management')}


def dataset_for_key(store,key):
    if isinstance(key,str) and key.startswith('PREVIEW-'):return key[8:]
    if isinstance(key,str) and key.startswith('RUN-'):
        with store.db() as db:
            row=db.execute('SELECT dataset_id FROM run WHERE id=?',(key,)).fetchone()
        return row[0] if row else None
    return None


def assert_dataset_active(store,dataset_id):
    if not dataset_id:return
    with store.db() as db:row=db.execute('SELECT 1 FROM dataset WHERE id=?',(dataset_id,)).fetchone()
    if not row:raise DatasetError('数据集不存在或已永久删除。',dataset_ids=[dataset_id],code='DATASET_NOT_FOUND',status=404)
    if dataset_states(store).get(dataset_id,{}).get('trashed_at'):
        raise DatasetError('该数据集已移入回收站，请恢复后使用。',dataset_ids=[dataset_id],code='DATASET_TRASHED')


def canonical(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'))
def digest(value):return hashlib.sha256(canonical(value).encode()).hexdigest()
def now():return datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='microseconds')
def placeholders(values):return ','.join('?' for _ in values)


class DatasetManagement:
    def __init__(self,store,lock,*,exports_root=None):
        self.store,self.lock=store,lock
        self.runtime=store.path.parent.resolve()
        self.roots={'dispatch':self.runtime/'dispatch','adapter':self.runtime/'adapter','exports':Path(exports_root or self.runtime/'exports/ui06').resolve()}
        self.active={}
        with store.db() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS dataset_management(
                dataset_id TEXT PRIMARY KEY REFERENCES dataset(id),trashed_at TEXT,updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS dataset_purge_log(
                id TEXT PRIMARY KEY,created_at TEXT NOT NULL,dataset_ids TEXT NOT NULL,manifest TEXT NOT NULL,
                backup_ref TEXT NOT NULL,status TEXT NOT NULL,cleanup_error TEXT NOT NULL DEFAULT '');''')

    @contextmanager
    def activity(self,dataset_id=None,key=None):
        with self.lock:
            key_dataset=dataset_for_key(self.store,key)
            if dataset_id and key_dataset and dataset_id!=key_dataset:raise DatasetError('数据集与运行不匹配。',dataset_ids=[dataset_id],status=400)
            dataset_id=key_dataset or dataset_id
            assert_dataset_active(self.store,dataset_id)
            if dataset_id:self.active[dataset_id]=self.active.get(dataset_id,0)+1
        try:yield
        finally:
            if dataset_id:
                with self.lock:
                    self.active[dataset_id]-=1
                    if not self.active[dataset_id]:self.active.pop(dataset_id)

    @staticmethod
    def ids(body):
        values=body.get('dataset_ids') if isinstance(body,dict) else None
        if not isinstance(values,list) or not values or len(values)>100 or any(not isinstance(v,str) or not re.fullmatch(r'DS-[a-f0-9]{12}',v) for v in values):
            raise ValueError('请选择1至100个有效数据集')
        return sorted(set(values))

    @staticmethod
    def exists(db,table,schema='main'):
        return bool(db.execute(f"SELECT 1 FROM {schema}.sqlite_master WHERE type='table' AND name=?",(table,)).fetchone())

    def require(self,db,ids):
        rows=[dict(r) for r in db.execute(f'SELECT id,filename,version,sha,created_at FROM dataset WHERE id IN ({placeholders(ids)}) ORDER BY id',ids)]
        missing=set(ids)-{r['id'] for r in rows}
        if missing:raise DatasetError('数据集不存在：'+'、'.join(sorted(missing)),dataset_ids=missing,code='DATASET_NOT_FOUND',status=404)
        return rows

    def runs(self,db,ids):
        job=self.exists(db,'dispatch_job');managed=self.exists(db,'run_management')
        sql="SELECT r.id,r.dataset_id,r.created_at,"+('COALESCE(j.status,r.status)' if job else 'r.status')+' AS status,'
        sql+=("COALESCE(m.display_name,'') AS display_name,m.trashed_at" if managed else "'' AS display_name,NULL AS trashed_at")
        sql+=' FROM run r'+(' LEFT JOIN dispatch_job j ON j.run_id=r.id' if job else '')+(' LEFT JOIN run_management m ON m.run_id=r.id' if managed else '')
        return [dict(r) for r in db.execute(sql+f' WHERE r.dataset_id IN ({placeholders(ids)}) ORDER BY r.id',ids)]

    def idle(self,ids,runs):
        busy=[r['id'] for r in runs if r['status'] in ('排队中','计算中')]
        active=[key for key in ids if self.active.get(key)]
        if busy or active:raise DatasetError('关联运行正在排队、计算或处理请求，请完成后重试。',dataset_ids=ids,run_ids=busy)

    def catalog(self,*,visibility='active',q='',page=1):
        if visibility not in ('active','trash'):raise ValueError('数据集范围须为active或trash')
        page=int(page)
        if page<1:raise ValueError('页码无效')
        states=dataset_states(self.store);items=[]
        with self.store.db() as db:
            datasets=[dict(r) for r in db.execute('SELECT id,version,filename,sha,created_at FROM dataset ORDER BY rowid DESC')]
            runs=self.runs(db,[r['id'] for r in datasets]) if datasets else []
            for row in datasets:
                row.update(states.get(row['id'],{'trashed_at':None}));related=[r for r in runs if r['dataset_id']==row['id']]
                if bool(row['trashed_at'])!=(visibility=='trash'):continue
                if q.strip().casefold() not in (row['filename']+' '+row['id']).casefold():continue
                row['cargo_records']=db.execute('SELECT COUNT(*) FROM imported_cargo WHERE dataset_id=?',(row['id'],)).fetchone()[0]
                row['orders']=db.execute('SELECT COUNT(*) FROM imported_order WHERE dataset_id=?',(row['id'],)).fetchone()[0]
                row['vehicles']=db.execute('SELECT COUNT(*) FROM imported_vehicle WHERE dataset_id=?',(row['id'],)).fetchone()[0]
                row['original_bytes']=db.execute('SELECT COALESCE(SUM(length(f.content)),0) FROM import_file f JOIN import_batch b ON f.batch_id=b.id WHERE b.dataset_id=?',(row['id'],)).fetchone()[0]
                row['runs']=related;row['busy']=any(r['status'] in ('排队中','计算中') for r in related) or bool(self.active.get(row['id']))
                from backend import source_info
                row.update(source_info(row['sha']));items.append(row)
        total=len(items);page=min(page,max(1,(total+9)//10))
        return {'items':items[(page-1)*10:page*10],'total':total,'page':page,'size':10,'visibility':visibility}

    def original(self,dataset_id):
        with self.store.db() as db:
            self.require(db,[dataset_id])
            row=db.execute('SELECT f.filename,f.content,f.sha FROM import_file f JOIN import_batch b ON f.batch_id=b.id WHERE b.dataset_id=? ORDER BY f.rowid DESC LIMIT 1',(dataset_id,)).fetchone()
        if not row:raise DatasetError('原始导入文件不存在',dataset_ids=[dataset_id],status=404)
        if hashlib.sha256(row['content']).hexdigest()!=row['sha']:raise DatasetError('原始文件校验失败，请检查备份。',dataset_ids=[dataset_id])
        return row['content'],Path(row['filename']).name

    def set_trashed(self,body,*,trashed):
        ids=self.ids(body)
        with self.lock,self.store.db() as db:
            db.execute('BEGIN IMMEDIATE');self.require(db,ids);self.idle(ids,self.runs(db,ids))
            for key in ids:
                row=db.execute('SELECT trashed_at FROM dataset_management WHERE dataset_id=?',(key,)).fetchone()
                if bool(row and row[0])==trashed:continue
                stamp=now();db.execute('INSERT OR REPLACE INTO dataset_management VALUES(?,?,?)',(key,stamp if trashed else None,stamp))
        return {'dataset_ids':ids,'visibility':'trash' if trashed else 'active'}

    @contextmanager
    def database(self):
        with self.store.db() as db:
            for alias,name in [('wh','warehouse.sqlite3'),('ev','event_index.sqlite3'),('ag','agent.sqlite3')]:
                path=self.runtime/name
                if path.exists():db.execute(f'ATTACH DATABASE ? AS {alias}',(str(path),))
            yield db

    def checked(self,path,root):
        root=root.resolve();path=Path(path)
        if path.is_symlink() or getattr(path.lstat(),'st_file_attributes',0)&stat.FILE_ATTRIBUTE_REPARSE_POINT:raise DatasetError('关联文件包含链接，请先复核。')
        resolved=path.resolve()
        if resolved==root or root not in resolved.parents:raise DatasetError('关联文件超出允许清理的目录。')
        return resolved

    def file_groups(self,ids,runs,keys):
        groups=[]
        for root_name in ('dispatch','adapter'):
            for key in sorted(set([r['id'] for r in runs]+keys)):
                if not re.fullmatch(r'(?:RUN-[a-f0-9]{12}|PREVIEW-DS-[a-f0-9]{12})',key):continue
                path=self.roots[root_name]/key
                if path.exists():groups.append((root_name,path))
        exports=self.roots['exports']
        if exports.exists():
            for path in sorted(exports.iterdir()):
                if not re.fullmatch('[a-f0-9]{32}',path.name) or not path.is_dir():continue
                self.checked(path,exports);record=path/'export_record.json'
                if not record.exists():continue
                self.checked(record,exports)
                try:data=json.loads(record.read_text(encoding='utf-8'))
                except (ValueError,OSError):raise DatasetError('导出清单无法读取，请先复核。')
                if data.get('dataset_id') in ids or data.get('run_id') in {r['id'] for r in runs} or data.get('key') in keys:groups.append(('exports',path))
        result=[]
        for root_name,path in groups:
            root=self.roots[root_name];path=self.checked(path,root);files=[]
            for entry in sorted(path.rglob('*')):
                self.checked(entry,root)
                if entry.is_file():files.append({'name':entry.relative_to(path).as_posix(),'bytes':entry.stat().st_size,'sha256':hashlib.sha256(entry.read_bytes()).hexdigest()})
            result.append({'root':root_name,'name':path.relative_to(root).as_posix(),'files':files})
        return result

    def scope(self,db,ids):
        datasets=self.require(db,ids);runs=self.runs(db,ids);self.idle(ids,runs)
        keys=sorted({r['id'] for r in runs}|{'PREVIEW-'+key for key in ids});ids_sql=placeholders(ids)
        schemas={r[1] for r in db.execute('PRAGMA database_list')}
        if 'wh' in schemas:
            models=list(db.execute(f'SELECT key,dataset_id FROM wh.simulation WHERE dataset_id IN ({ids_sql}) OR key IN ({placeholders(keys)})',ids+keys))
            if any(r['dataset_id'] not in ids for r in models):raise DatasetError('回放归属存在跨数据集冲突，请先复核。')
            keys=sorted(set(keys)|{r['key'] for r in models})
        if 'ev' in schemas and self.exists(db,'event_model','ev'):
            models=list(db.execute(f'SELECT key,dataset_id FROM ev.event_model WHERE dataset_id IN ({ids_sql}) OR key IN ({placeholders(keys)})',ids+keys))
            if any(r['dataset_id'] not in ids for r in models):raise DatasetError('事件归属存在跨数据集冲突，请先复核。')
            keys=sorted(set(keys)|{r['key'] for r in models})
        counts={}
        def count(label,table,where,args,schema='main'):
            counts[label]=db.execute(f'SELECT COUNT(*) FROM {schema}.{table} WHERE '+where,args).fetchone()[0] if schema in schemas and self.exists(db,table,schema) else 0
        for table in ('imported_order','imported_cargo','imported_vehicle','import_issue','import_batch'):
            count(table,table,f'dataset_id IN ({ids_sql})',ids)
        count('original_files','import_file',f'batch_id IN (SELECT id FROM import_batch WHERE dataset_id IN ({ids_sql}))',ids)
        for label,table in [('replays','simulation'),('progress','progress'),('attempts','attempt')]:count(label,table,f'key IN ({placeholders(keys)})',keys,'wh')
        count('events','event',f'key IN ({placeholders(keys)})',keys,'ev')
        count('event_models','event_model',f'dataset_id IN ({ids_sql}) OR key IN ({placeholders(keys)})',ids+keys,'ev')
        conversation_where=f'dataset_id IN ({ids_sql}) OR key IN ({placeholders(keys)})'
        count('conversations','conversation',conversation_where,ids+keys,'ag')
        count('messages','message',f'conversation_id IN (SELECT id FROM ag.conversation WHERE {conversation_where})',ids+keys,'ag')
        count('tool_calls','tool_call',f'message_id IN (SELECT id FROM ag.message WHERE conversation_id IN (SELECT id FROM ag.conversation WHERE {conversation_where}))',ids+keys,'ag')
        files=self.file_groups(ids,runs,keys)
        states=dataset_states(self.store)
        result={'dataset_ids':ids,'datasets':[{**d,'trashed_at':states.get(d['id'],{}).get('trashed_at')} for d in datasets],'runs':runs,'keys':keys,'counts':counts,'files':files,'file_count':sum(len(g['files']) for g in files),'file_bytes':sum(f['bytes'] for g in files for f in g['files'])}
        result['token']=digest(result)
        return result

    def impact(self,body):
        ids=self.ids(body)
        with self.lock,self.database() as db:return self.scope(db,ids)

    def backup(self,operation,plan):
        folder=self.runtime/'dataset-management-backups'/operation;folder.mkdir(parents=True,exist_ok=False)
        database_hashes={}
        for source,name in [(self.store.path,'showcase.sqlite3')]+[(self.runtime/name,name) for name in ['warehouse.sqlite3','event_index.sqlite3','agent.sqlite3']]:
            if not source.exists():continue
            # Each SQLite backup is a consistent snapshot, including the original upload BLOBs.
            source_db=sqlite3.connect(source.as_uri()+'?mode=ro',uri=True);target=sqlite3.connect(folder/name)
            try:
                source_db.backup(target)
                if target.execute('PRAGMA quick_check').fetchone()[0]!='ok':raise DatasetError('数据库备份校验失败，数据尚未删除。')
            finally:source_db.close();target.close()
            database_hashes[name]=hashlib.sha256((folder/name).read_bytes()).hexdigest()
        for group in plan['files']:
            source=self.roots[group['root']]/group['name'];target=folder/'files'/group['root']/group['name']
            for file in group['files']:
                path=self.checked(source/file['name'],self.roots[group['root']]);out=target/file['name'];out.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(path,out)
                if hashlib.sha256(out.read_bytes()).hexdigest()!=file['sha256']:raise DatasetError('关联文件备份校验失败，数据尚未删除。')
        (folder/'manifest.json').write_text(canonical(plan),encoding='utf-8')
        (folder/'database_hashes.json').write_text(canonical(database_hashes),encoding='utf-8')
        return folder

    def purge(self,body):
        ids=self.ids(body)
        if body.get('confirmation')!='永久删除' or not isinstance(body.get('token'),str):raise ValueError('请先查看影响范围，并输入“永久删除”确认')
        with self.lock,self.database() as db:
            plan=self.scope(db,ids)
            if any(not d['trashed_at'] for d in plan['datasets']):raise DatasetError('请先将数据集移入回收站。',dataset_ids=ids)
            if plan['token']!=body['token']:raise DatasetError('关联数据已变化，请重新查看删除范围。',dataset_ids=ids,code='IMPACT_CHANGED')
            for row in db.execute('PRAGMA database_list'):
                if row[1]!='temp' and db.execute(f'PRAGMA {row[1]}.journal_mode').fetchone()[0]!='delete':raise DatasetError('当前数据库日志模式不支持跨库原子删除，请先复核配置。')
            db.execute('BEGIN IMMEDIATE')
            if self.scope(db,ids)['token']!=plan['token']:raise DatasetError('关联数据已变化，请重新查看删除范围。',dataset_ids=ids,code='IMPACT_CHANGED')
            # Reserve every attached database before taking their backups, so the
            # four snapshots describe the same quiescent state across databases.
            operation=uuid.uuid4().hex;folder=self.backup(operation,plan)
            keys=plan['keys'];run_ids=[r['id'] for r in plan['runs']];schemas={r[1] for r in db.execute('PRAGMA database_list')};ids_sql=placeholders(ids);keys_sql=placeholders(keys)
            def delete(table,where,args,schema='main'):
                if schema in schemas and self.exists(db,table,schema):db.execute(f'DELETE FROM {schema}.{table} WHERE '+where,args)
            for table in ('progress','attempt','simulation'):delete(table,f'key IN ({keys_sql})',keys,'wh')
            for table in ('event','event_model'):delete(table,f'key IN ({keys_sql})',keys,'ev')
            where=f'dataset_id IN ({ids_sql}) OR key IN ({keys_sql})';args=ids+keys
            delete('tool_call',f'message_id IN (SELECT id FROM ag.message WHERE conversation_id IN (SELECT id FROM ag.conversation WHERE {where}))',args,'ag')
            delete('message',f'conversation_id IN (SELECT id FROM ag.conversation WHERE {where})',args,'ag')
            delete('conversation',where,args,'ag')
            if run_ids:
                rs=placeholders(run_ids)
                for table in ('dispatch_job','dispatch_binding','run_management'):delete(table,f'run_id IN ({rs})',run_ids)
                delete('dispatch_draft',f'dataset_id IN ({ids_sql}) OR run_id IN ({rs})',ids+run_ids)
                # DDL and snapshot deletion are one SQLite transaction. Other writers cannot
                # observe a missing trigger; rollback restores both the trigger and all rows.
                trigger=db.execute("SELECT sql FROM sqlite_master WHERE type='trigger' AND name='snapshot_no_delete'").fetchone()
                if not trigger:raise DatasetError('输入快照保护触发器缺失，停止删除。')
                db.execute('DROP TRIGGER snapshot_no_delete')
                delete('run_input_snapshot',f'run_id IN ({rs})',run_ids)
                db.execute(trigger[0])
                delete('run',f'id IN ({rs})',run_ids)
            delete('dispatch_draft',f'dataset_id IN ({ids_sql})',ids)
            delete('import_file',f'batch_id IN (SELECT id FROM import_batch WHERE dataset_id IN ({ids_sql}))',ids)
            for table in ('imported_order','imported_cargo','imported_vehicle','import_issue','import_batch','dataset_management'):delete(table,f'dataset_id IN ({ids_sql})',ids)
            delete('dataset',f'id IN ({ids_sql})',ids)
            db.execute('INSERT INTO dataset_purge_log VALUES(?,?,?,?,?,?,?)',(operation,now(),canonical(ids),canonical(plan),folder.relative_to(self.runtime).as_posix(),'files_pending',''))
        return self.cleanup(operation)

    def operations(self):
        with self.store.db() as db:rows=[dict(r) for r in db.execute('SELECT id,created_at,dataset_ids,status,cleanup_error FROM dataset_purge_log ORDER BY rowid DESC LIMIT 30')]
        for row in rows:row['dataset_ids']=json.loads(row['dataset_ids'])
        return {'items':rows}

    def cleanup(self,operation):
        if not re.fullmatch('[a-f0-9]{32}',operation):raise ValueError('删除记录编号无效')
        with self.lock:
            with self.store.db() as db:row=db.execute('SELECT * FROM dataset_purge_log WHERE id=?',(operation,)).fetchone()
            if not row:raise DatasetError('删除记录不存在',status=404)
            plan=json.loads(row['manifest']);folder=self.checked(self.runtime/row['backup_ref'],self.runtime/'dataset-management-backups');errors=[]
            if row['status']!='complete':
                for group in plan['files']:
                    try:
                        root=self.roots[group['root']];path=root/group['name']
                        if not path.exists():continue
                        path=self.checked(path,root);expected={f['name']:f['sha256'] for f in group['files']}
                        for file in group['files']:
                            backup=folder/'files'/group['root']/group['name']/file['name']
                            self.checked(backup,folder)
                            if hashlib.sha256(backup.read_bytes()).hexdigest()!=file['sha256']:raise ValueError('备份校验失败')
                        entries=sorted(path.rglob('*'),key=lambda p:len(p.parts),reverse=True)
                        for entry in entries:
                            self.checked(entry,root)
                            if entry.is_file() and (entry.relative_to(path).as_posix() not in expected or hashlib.sha256(entry.read_bytes()).hexdigest()!=expected[entry.relative_to(path).as_posix()]):raise ValueError('文件内容已变化，保留以供复核')
                        for entry in entries:
                            if entry.is_file():entry.unlink()
                            else:entry.rmdir()
                        path.rmdir()
                    except (OSError,ValueError) as e:errors.append(group['root']+'/'+group['name']+'：'+str(e))
                with self.store.db() as db:db.execute('UPDATE dataset_purge_log SET status=?,cleanup_error=? WHERE id=?',('files_pending' if errors else 'complete','；'.join(errors),operation))
            return {'operation_id':operation,'dataset_ids':plan['dataset_ids'],'status':'files_pending' if errors else 'complete','cleanup_error':'；'.join(errors),'run_ids':[r['id'] for r in plan['runs']]}
