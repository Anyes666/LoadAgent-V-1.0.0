"""Read-only optional metadata overlay, including databases predating dispatch v1."""
import json
from run_management import run_metadata

def metadata(store, run_id):
    if not run_id or not run_id.startswith('RUN-'):return {}
    with store.db() as db:
        exists=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='dispatch_binding'").fetchone()
        if not exists:return run_metadata(store,run_id)
        b=db.execute('SELECT * FROM dispatch_binding WHERE run_id=?',(run_id,)).fetchone()
        if not b:return run_metadata(store,run_id)
        j=db.execute('SELECT * FROM dispatch_job WHERE run_id=?',(run_id,)).fetchone()
    return {**dict(b),**(dict(j) if j else {}),'config':json.loads(b['config']),'identity':json.loads(b['identity']),**run_metadata(store,run_id)}

def result_available(store, key, *, binding=None):
    """Legacy replays are read as before. Managed replays need a publish marker."""
    if not key or not key.startswith('RUN-'):
        return True
    if binding is None:
        binding = metadata(store, key)
    return not binding.get('strategy_id') or binding.get('result_ref') == key

def unpublished_results(store):
    with store.db() as db:
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='dispatch_binding'").fetchone()
        if not exists:
            return set()
        return {r[0] for r in db.execute(
            "SELECT b.run_id FROM dispatch_binding b LEFT JOIN dispatch_job j ON j.run_id=b.run_id "
            "WHERE j.result_ref IS NULL OR j.result_ref<>b.run_id")}
