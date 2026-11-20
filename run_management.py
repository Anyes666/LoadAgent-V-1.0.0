"""Mutable presentation metadata over immutable run inputs and results."""
from datetime import datetime, timezone, timedelta


class RunManagementError(ValueError):
    def __init__(self, message, *, code='RUN_CONFLICT', run_ids=(), status=409):
        super().__init__(message)
        self.code, self.run_ids, self.status = code, list(run_ids), status


def management_map(store):
    from dataset_management import dataset_states
    states=dataset_states(store)
    with store.db() as db:
        result={r['id']:{'dataset_trashed_at':states.get(r['dataset_id'],{}).get('trashed_at')} for r in db.execute('SELECT id,dataset_id FROM run')}
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='run_management' AND type='table'").fetchone():
            for row in db.execute('SELECT * FROM run_management'):result.setdefault(row['run_id'],{}).update(dict(row))
        return result


def run_metadata(store, run_id):
    defaults = dict(display_name='', note='', trashed_at=None, updated_at=None, dataset_trashed_at=None)
    if not run_id or not run_id.startswith('RUN-'):
        return defaults
    from dataset_management import dataset_for_key,dataset_states
    defaults['dataset_trashed_at']=dataset_states(store).get(dataset_for_key(store,run_id),{}).get('trashed_at')
    with store.db() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='run_management' AND type='table'").fetchone():
            return defaults
        row = db.execute('SELECT * FROM run_management WHERE run_id=?', (run_id,)).fetchone()
    return {**defaults, **(dict(row) if row else {})}


def assert_active(store, key):
    from dataset_management import dataset_for_key,assert_dataset_active
    dataset=dataset_for_key(store,key)
    if isinstance(key,str) and key.startswith('RUN-') and not dataset:raise RunManagementError('运行不存在或已永久删除。',code='RUN_NOT_FOUND',run_ids=[key],status=404)
    assert_dataset_active(store,dataset)
    if run_metadata(store, key)['trashed_at']:
        raise RunManagementError('该运行已移入回收站，请恢复后查看。', code='RUN_TRASHED', run_ids=[key])


class RunManagement:
    def __init__(self, store, lock):
        self.store, self.lock = store, lock
        with store.db() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS run_management(
                run_id TEXT PRIMARY KEY REFERENCES run(id), display_name TEXT NOT NULL DEFAULT '',
                note TEXT NOT NULL DEFAULT '', trashed_at TEXT, updated_at TEXT NOT NULL)''')

    @staticmethod
    def now():
        return datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='microseconds')

    def update(self, run_id, body):
        if not isinstance(body, dict) or not body or set(body) - {'display_name', 'note'}:
            raise ValueError('仅允许修改运行名称和备注')
        changes = {}
        for key, value in body.items():
            if not isinstance(value, str):
                raise ValueError('运行名称和备注须为文本')
            value = value.strip()
            if len(value) > (80 if key == 'display_name' else 1000):
                raise ValueError('运行名称最多80字' if key == 'display_name' else '备注最多1000字')
            changes[key] = value
        with self.lock, self.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            self._require(db, [run_id])
            old = db.execute('SELECT * FROM run_management WHERE run_id=?', (run_id,)).fetchone()
            values = {**dict(display_name='', note='', trashed_at=None), **(dict(old) if old else {}), **changes}
            if not old or any(old[key] != value for key, value in changes.items()):
                db.execute('INSERT OR REPLACE INTO run_management VALUES(?,?,?,?,?)',
                           (run_id, values['display_name'], values['note'], values['trashed_at'], self.now()))
        return {'run_id': run_id, **run_metadata(self.store, run_id)}

    @staticmethod
    def _require(db, ids):
        missing = [key for key in ids if not db.execute('SELECT 1 FROM run WHERE id=?', (key,)).fetchone()]
        if missing:
            raise RunManagementError('运行不存在：' + '、'.join(missing), code='RUN_NOT_FOUND', run_ids=missing, status=404)

    def set_trashed(self, body, *, trashed):
        ids = body.get('run_ids') if isinstance(body, dict) else None
        if not isinstance(ids, list) or not ids or any(not isinstance(key, str) or not key.startswith('RUN-') for key in ids):
            raise ValueError('请选择至少一条有效运行记录')
        ids = list(dict.fromkeys(ids))
        with self.lock, self.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            self._require(db, ids)
            if trashed and db.execute("SELECT 1 FROM sqlite_master WHERE name='dispatch_job'").fetchone():
                busy = [key for key in ids if db.execute("SELECT 1 FROM dispatch_job WHERE run_id=? AND status IN ('排队中','计算中')", (key,)).fetchone()]
                if busy:
                    raise RunManagementError('以下运行正在排队或计算，整批未移入回收站：' + '、'.join(busy), run_ids=busy)
            now = self.now()
            for key in ids:
                old = db.execute('SELECT * FROM run_management WHERE run_id=?', (key,)).fetchone()
                if bool(old and old['trashed_at']) == trashed:
                    continue
                db.execute('INSERT OR REPLACE INTO run_management VALUES(?,?,?,?,?)',
                           (key, old['display_name'] if old else '', old['note'] if old else '', now if trashed else None, now))
        return {'run_ids': ids, 'visibility': 'trash' if trashed else 'active'}
