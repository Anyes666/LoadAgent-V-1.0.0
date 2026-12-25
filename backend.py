"""SHOWCASE-UI-01. Isolated intake API; no dependency on LoadAgent runtime."""
from __future__ import annotations
import argparse, base64, hashlib, json, math, sqlite3, uuid
from datetime import datetime, timezone, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile
from contextlib import contextmanager
from openpyxl import Workbook, load_workbook

ROOT = Path(__file__).resolve().parent
TZ = timezone(timedelta(hours=8))
CARGO_HEADERS = ['订单号','货物ID','运单号','专线','目的地省份','到场时间','数量','单件重量千克','长度米','宽度米','高度米','尺寸来源','货物类型','装载要求','历史运费元']
VEHICLE_HEADERS = ['车辆ID','车型','专线','到场时间','最大载重千克','最大容积立方米','车厢内长米','车厢内宽米','车厢内高米']
def now(): return datetime.now(TZ).isoformat(timespec='seconds')
def uid(prefix): return prefix+'-'+uuid.uuid4().hex[:12]
def dumps(value): return json.dumps(value, ensure_ascii=False, allow_nan=False, default=str)
def digest(data): return hashlib.sha256(data).hexdigest()
def text(value): return '' if value is None else str(value).strip()

def source_info(file_hash):
    """Display provenance by verified content identity, never by filename."""
    registry=ROOT/'reference/dataset_sources.json'
    if registry.exists():
        known=json.loads(registry.read_text(encoding='utf-8')).get(file_hash)
        if known: return known
    return dict(source_kind='USER_IMPORT',source_label='用户导入',source_description='来源尚未核验')

TEMPLATE_NAMES = {'':'LoadAgent_双Sheet计划模板.xlsx', 'S1':'LoadAgent_S1运行模板.xlsx',
                  'COST_V2':'LoadAgent_COST_V2.xlsx','COST_NATIVE':'LoadAgent_COST运行模板.xlsx'}


def strategy_input_guide(strategy):
    """Describe the current strategy inputs without altering dispatch admission."""
    if strategy == 'S1':
        from adapter import capabilities
        cap = capabilities()
        return {
            'limits': {'orders':400, 'physical_units':800, 'vehicles':cap.get('vehicle_limit')},
            'lanes':cap['lanes'], 'reference_vehicle_types':cap['types'],
        }
    from cost_input import SEARCH_LIMITS, INITIAL_EVENT_LIMIT, FEEDBACK_EVENT_LIMIT
    if strategy=='COST_V2':
        return {'limits': {'orders_per_lane_window':SEARCH_LIMITS['orders'],
                           'vehicles_per_lane_window':SEARCH_LIMITS['vehicles'],
                           'event_page_size':INITIAL_EVENT_LIMIT, 'trip_feedback_events':FEEDBACK_EVENT_LIMIT}}
    return {'limits': {'orders':SEARCH_LIMITS['orders'], 'vehicles':SEARCH_LIMITS['vehicles'], 'lanes':1,
                       'initial_events':INITIAL_EVENT_LIMIT, 'trip_feedback_events':FEEDBACK_EVENT_LIMIT}}


def template(strategy='', format=''):
    if format:
        if format!='loading-unit-plan-v2' or strategy!='COST_V2':raise ValueError('装载单元模板请选择 COST_V2')
        from dispatch_loading_units import template as loading_template
        return loading_template()
    if strategy not in TEMPLATE_NAMES:
        raise ValueError('模板策略须为 S1 或 COST_NATIVE')
    extra_headers, notes = [], []
    if strategy:
        guide = strategy_input_guide(strategy)
        limits = guide['limits']
        notes = [f'{strategy} 调度输入 · P0 契约',
                 '按实际车厢填写内尺寸和最大载重。声明最大容积低于几何容积时，当前策略会在运行前阻断。',
                 '结构化属性可填是/否、yes/no、Excel布尔值或数值0/1。装载要求用于文字说明。']
        if strategy == 'S1':
            from dispatch_inputs import S1_FLAGS
            extra_headers = [*S1_FLAGS, '仿真报价元']
            vehicle_limit = limits['vehicles'] if limits['vehicles'] is not None else '待原生探针确认'
            notes += [
                f"规模上限为 {limits['orders']} 票、{limits['physical_units']} 件、{vehicle_limit} 辆车。",
                '当前注册专线 · '+('、'.join(guide['lanes']) or '原生探针暂不可用'),
                '当前参考车型 · '+('、'.join(guide['reference_vehicle_types']) or '原生探针暂不可用'),
                '逐票填写有限正数的仿真报价元，历史运费元单独保留。逐行明确六项货物属性与尺寸来源。',
                '当前参考计费入口要求数据集已按文件哈希登记为合成演示，并在运行向导确认参考计费。',
            ]
        else:
            extra_headers = ['易碎','允许堆叠','允许旋转','承压状态']
            notes += [
                (f"每个专线窗口最多 {limits['orders_per_lane_window']} 单、{limits['vehicles_per_lane_window']} 车。"
                 if strategy=='COST_V2' else f"完整运行集合最多 {limits['orders']} 单、{limits['vehicles']} 车。货物和车辆须使用同一专线。"),
                (f"初始事件每页 {limits['event_page_size']} 条，按仿真时钟接入。每车次最多 {limits['trip_feedback_events']} 条反馈。"
                 if strategy=='COST_V2' else f"原生预算为 {limits['initial_events']} 条初始事件、每车次 {limits['trip_feedback_events']} 条反馈。"),
                '逐行明确易碎、允许堆叠、允许旋转和尺寸来源。允许堆叠时还须明确可承压。',
                '在运行向导的配置附录填写逐单就绪与截止、质量及包装依据、逐车报价及计费起点、拼单与作业资源。',
                'COST 配置中的费用单位为整数分。已登记的合成演示可在运行向导加载受控预设。',
            ]
    wb=Workbook(); wb.remove(wb.active)
    for name, headers in [('货物到场计划',CARGO_HEADERS+extra_headers),('车辆到场计划',VEHICLE_HEADERS)]:
        ws=wb.create_sheet(name); ws.append(headers); ws.freeze_panes='A2'; ws.auto_filter.ref=ws.dimensions
        for c in ws[1]:
            from openpyxl.styles import PatternFill, Font
            c.fill=PatternFill('solid',fgColor='1358E8'); c.font=Font(color='FFFFFF',bold=True)
            ws.column_dimensions[c.column_letter].width=24
    ws=wb.create_sheet('填写说明')
    for line in notes+['SHOWCASE-UI01-v1 · 北京时间UTC+08:00，保留秒。编号用文本格式保存，保留前导零。',
        '数量为物理件数；重量为单件千克；尺寸为单件米。总重量=数量×单件重量，总体积=数量×长×宽×高。',
        '尺寸来源：measured（实测）、declared（申报）、synthetic（模拟尺寸）、UNKNOWN（未知）。',
        '车辆到场时间为到场时刻。车厢三维尺寸、最大载重和最大容积均须提供；每行一辆车。',
        '订单号与货物ID分别唯一；历史货物单表可用运单号作为订单号。历史运费元为整票收入，空白保留未知。',
        '目的地省份按明确字段填写。未提供可靠映射时显示待确认省份。UNKNOWN业务属性保留原值。',
        '导入校验用于检查工作簿和生成预览。创建运行前，在运行向导完成所选策略的运行前检查。']:
        ws.append([line])
    ws.column_dimensions['A'].width=120
    out=BytesIO(); wb.save(out); return out.getvalue()

def parse(data: bytes, filename: str, *, _allow_multi=False):
    if not filename.lower().endswith('.xlsx'): raise ValueError('请上传.xlsx工作簿；旧.xls请先另存为.xlsx')
    if len(data)>16*1024*1024: raise ValueError('文件超过16MiB')
    with ZipFile(BytesIO(data)) as z:
        if sum(i.file_size for i in z.infolist())>96*1024*1024: raise ValueError('工作簿解压内容超过96MiB')
    wb=load_workbook(BytesIO(data),read_only=True,data_only=False)
    if '四方向实验订单' in wb.sheetnames:
        from workbench.competition.input import parse_workbook
        try:return parse_workbook(data,filename,wb)
        finally:wb.close()
    if '包装规格' in wb.sheetnames or ('填写说明' in wb.sheetnames and wb['填写说明']['A1'].value=='loading-unit-plan-v2'):
        from dispatch_loading_units import parse_workbook
        return parse_workbook(data,filename,wb)
    issues=[]; cargo=[]; vehicles=[]
    def issue(sheet,row,obj,field,reason,severity='错误'):
        issues.append(dict(sheet=sheet,row=row,object=obj,field=field,reason=reason,severity=severity))
    def num(v,s,n,o,k, required=True,integer=False):
        if v is None or text(v).upper()=='UNKNOWN' or text(v)=='':
            if required: issue(s,n,o,k,'缺失或UNKNOWN，需补充')
            return None
        try:
            x=float(v)
            if not math.isfinite(x) or x<=0 or (integer and not x.is_integer()): raise ValueError()
            return int(x) if integer else x
        except (TypeError,ValueError): issue(s,n,o,k,'须为正整数' if integer else '须为有限正数'); return None
    def at(v,s,n,o):
        try:
            if isinstance(v,datetime): dt=v
            else:
                val=text(v)
                if ' ' not in val and 'T' not in val: raise ValueError()
                dt=datetime.fromisoformat(val.replace('Z','+00:00'))
            if dt.tzinfo is None: dt=dt.replace(tzinfo=TZ)
            return dt.astimezone(TZ).isoformat(timespec='seconds')
        except (ValueError,TypeError): issue(s,n,o,'到场时间','缺失或非法日期，须含完整日期和时分秒'); return None
    try:
        for sheet, target, required in [('货物到场计划',cargo,['货物ID','专线','到场时间','数量','单件重量千克','长度米','宽度米','高度米','尺寸来源']),('车辆到场计划',vehicles,VEHICLE_HEADERS)]:
            if sheet not in wb.sheetnames:
                issue(sheet,1,sheet,'工作表','未提供', '错误' if target is cargo else '警告'); continue
            rows=wb[sheet].iter_rows(); first=next(rows,())
            headers=[text(c.value) for c in first]
            if len(set(headers))!=len(headers): issue(sheet,1,sheet,'表头','存在重复或空白表头')
            for h in required:
                if h not in headers: issue(sheet,1,sheet,h,'必要表头缺失')
            seen={}
            for n,cells in enumerate(rows,2):
                if n>20001: raise ValueError('每个工作表最多20000条，未截断')
                if all(c.value is None for c in cells): continue
                raw={h:c.value for h,c in zip(headers,cells)}
                # Use Excel number format only for all-zero identifier formats.
                for h,c in zip(headers,cells):
                    if h in ['订单号','运单号','货物ID','车辆ID'] and isinstance(c.value,(int,float)):
                        raw[h]=format(int(c.value),'0'+str(len(c.number_format))+'d') if set(c.number_format)=={'0'} else str(c.value)
                    if c.data_type=='f': issue(sheet,n,text(raw.get('货物ID') or raw.get('车辆ID')),h,'公式单元格须提供明确值')
                obj=text(raw.get('货物ID') or raw.get('车辆ID'))
                row=dict(row=n,sheet=sheet,raw=raw,lane=text(raw.get('专线')),arrival=at(raw.get('到场时间'),sheet,n,obj))
                if not row['lane']: issue(sheet,n,obj,'专线','缺失')
                if target is cargo:
                    order=text(raw.get('订单号') or raw.get('运单号'))
                    row.update(order=order,id=obj,waybill=text(raw.get('运单号')),province=text(raw.get('目的地省份')) or '待确认省份',province_basis='Excel明确字段' if text(raw.get('目的地省份')) else '未提供明确省份或确认映射',type=text(raw.get('货物类型')) or 'UNKNOWN',requirements=text(raw.get('装载要求')) or 'UNKNOWN',dimension_source=text(raw.get('尺寸来源')) or 'UNKNOWN')
                    if row['province']=='待确认省份': issue(sheet,n,obj,'目的地省份','未提供明确省份或确认映射','警告')
                    q=num(raw.get('数量'),sheet,n,obj,'数量',integer=True)
                    w=num(raw.get('单件重量千克'),sheet,n,obj,'单件重量千克')
                    dims=[num(raw.get(k),sheet,n,obj,k) for k in ['长度米','宽度米','高度米']]
                    row.update(quantity=q,weight=q*w if q and w else None,volume=q*math.prod(dims) if q and all(dims) else None)
                    freight=raw.get('历史运费元',raw.get('模拟运费元'))
                    if freight is None or text(freight).upper() in ('','UNKNOWN'):
                        row['historical_freight_yuan']=None; issue(sheet,n,obj,'历史运费元','缺失，保留空值','警告')
                    else:
                        try:
                            f=float(freight)
                            if not math.isfinite(f) or f<0: raise ValueError()
                            row['historical_freight_yuan']=f
                        except (TypeError,ValueError): row['historical_freight_yuan']=None; issue(sheet,n,obj,'历史运费元','金额非法')
                    if row['dimension_source'] not in ('measured','declared','synthetic','UNKNOWN'): issue(sheet,n,obj,'尺寸来源','使用measured、declared、synthetic或UNKNOWN')
                    if row['dimension_source']=='UNKNOWN': issue(sheet,n,obj,'尺寸来源','尺寸来源未知','警告')
                    keys=([('订单号',order)] if not _allow_multi else [])+[('货物ID',obj)]
                    if not order:issue(sheet,n,obj,'订单号','缺失')
                else:
                    row.update(id=obj,type=text(raw.get('车型')),status='待到场')
                    row['weight']=num(raw.get('最大载重千克'),sheet,n,obj,'最大载重千克')
                    row['volume']=num(raw.get('最大容积立方米'),sheet,n,obj,'最大容积立方米')
                    dims=[num(raw.get(k),sheet,n,obj,k) for k in ['车厢内长米','车厢内宽米','车厢内高米']]
                    if row['volume'] and all(dims) and row['volume']>math.prod(dims)*1.01: issue(sheet,n,obj,'最大容积立方米','最大容积超过车厢几何容积')
                    if not row['type']: issue(sheet,n,obj,'车型','缺失')
                    if raw.get('数量') not in (None,1): issue(sheet,n,obj,'数量','每行应为一辆独立车辆')
                    keys=[('车辆ID',obj)]
                for k,v in keys:
                    if not v: issue(sheet,n,obj,k,'缺失')
                    elif (k,v) in seen: issue(sheet,n,obj,k,f'重复编号，与第{seen[k,v]}行冲突')
                    else: seen[k,v]=n
                target.append(row)
    finally: wb.close()
    if not cargo: issue('货物到场计划',1,'货物','记录','没有货物记录')
    if '车辆到场计划' in wb.sheetnames and not vehicles: issue('车辆到场计划',1,'车辆','记录','没有车辆记录')
    if vehicles:
        lanes={v['lane'] for v in vehicles}
        for c in cargo:
            if c['lane'] not in lanes: issue(c['sheet'],c['row'],c['id'],'专线','车辆计划中无匹配专线')
        for v in vehicles:
            if v['lane'] not in {c['lane'] for c in cargo}: issue(v['sheet'],v['row'],v['id'],'专线','货物计划中无匹配专线','警告')
    lineage_path=ROOT/'reference/verified_lineage.json'
    if lineage_path.exists():
        lineage=json.loads(lineage_path.read_text(encoding='utf-8'))
        if lineage['sha256']==digest(data):
            for c in cargo:
                source=lineage['rows'].get(c['order'])
                if source:
                    c['raw']['原始时间血缘']=source
                    c['raw']['时间依据']='原始企业入库时间（AP列），逐票核验PASS'
                    c['raw']['血缘审计SHA256']=lineage['audit_sha256']
    return dict(contract='showcase-ui01-v1',filename=Path(filename).name,sha256=digest(data),previewed_at=now(),cargo=cargo,vehicles=vehicles,issues=issues,mode='双计划' if vehicles else '仅货物预览',can_run=bool(cargo and vehicles) and not any(i['severity']=='错误' for i in issues),**source_info(digest(data)))

class Store:
    def __init__(self, path):
        self.path=Path(path); self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.db() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS dataset(id TEXT PRIMARY KEY,version INTEGER,sha TEXT,filename TEXT,created_at TEXT,payload TEXT);
            CREATE TABLE IF NOT EXISTS import_batch(id TEXT PRIMARY KEY,dataset_id TEXT REFERENCES dataset(id),created_at TEXT);
            CREATE TABLE IF NOT EXISTS import_file(batch_id TEXT REFERENCES import_batch(id),sha TEXT,filename TEXT,content BLOB);
            CREATE TABLE IF NOT EXISTS imported_order(dataset_id TEXT REFERENCES dataset(id),order_id TEXT,payload TEXT,PRIMARY KEY(dataset_id,order_id));
            CREATE TABLE IF NOT EXISTS imported_cargo(dataset_id TEXT REFERENCES dataset(id),row_number INTEGER,payload TEXT,PRIMARY KEY(dataset_id,row_number));
            CREATE TABLE IF NOT EXISTS imported_vehicle(dataset_id TEXT REFERENCES dataset(id),row_number INTEGER,payload TEXT,PRIMARY KEY(dataset_id,row_number));
            CREATE TABLE IF NOT EXISTS import_issue(dataset_id TEXT REFERENCES dataset(id),payload TEXT);
            CREATE TABLE IF NOT EXISTS run(id TEXT PRIMARY KEY,dataset_id TEXT REFERENCES dataset(id),status TEXT CHECK(status='未开始'),created_at TEXT);
            CREATE TABLE IF NOT EXISTS run_input_snapshot(run_id TEXT PRIMARY KEY REFERENCES run(id),sha TEXT,payload TEXT);
            CREATE TRIGGER IF NOT EXISTS snapshot_no_update BEFORE UPDATE ON run_input_snapshot BEGIN SELECT RAISE(ABORT,'snapshot immutable'); END;
            CREATE TRIGGER IF NOT EXISTS snapshot_no_delete BEFORE DELETE ON run_input_snapshot BEGIN SELECT RAISE(ABORT,'snapshot immutable'); END;
            CREATE TRIGGER IF NOT EXISTS dataset_no_update BEFORE UPDATE ON dataset BEGIN SELECT RAISE(ABORT,'dataset immutable'); END;
            CREATE TABLE IF NOT EXISTS dataset_version_counter(sha TEXT PRIMARY KEY,last_version INTEGER NOT NULL);
            INSERT INTO dataset_version_counter SELECT sha,MAX(version) FROM dataset GROUP BY sha
            ON CONFLICT(sha) DO UPDATE SET last_version=MAX(last_version,excluded.last_version);
            ''')
    @contextmanager
    def db(self):
        db=sqlite3.connect(self.path); db.row_factory=sqlite3.Row; db.execute('PRAGMA foreign_keys=ON')
        try:
            with db: yield db
        finally: db.close()
    def datasets(self,*,include_trashed=False):
        from dataset_management import dataset_states
        states=dataset_states(self)
        with self.db() as db:return [{**dict(r),**source_info(r['sha']),**states.get(r['id'],{'trashed_at':None})} for r in db.execute("SELECT id,version,filename,sha,created_at,json_extract(payload,'$.contract') AS contract FROM dataset ORDER BY rowid DESC") if include_trashed or not states.get(r['id'],{}).get('trashed_at')]
    def get(self,id,*,include_trashed=False):
        from dataset_management import assert_dataset_active
        if not include_trashed:assert_dataset_active(self,id)
        with self.db() as db:
            r=db.execute('SELECT payload FROM dataset WHERE id=?',(id,)).fetchone()
            if not r: raise ValueError('数据集不存在')
            p=json.loads(r[0]); return {**p,**source_info(p['sha256'])}
    def save(self,p,data,choice=None):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            previous=db.execute('SELECT id FROM dataset WHERE sha=? ORDER BY rowid DESC',(p['sha256'],)).fetchone()
            if previous and choice=='existing': return self.get(previous[0])
            if previous and choice!='new': raise ValueError('文件已导入，请明确选择使用已有数据集或创建新版本')
            id=uid('DS'); batch=uid('IMP'); version=db.execute('SELECT last_version FROM dataset_version_counter WHERE sha=?',(p['sha256'],)).fetchone(); version=version[0]+1 if version else 1
            db.execute('INSERT OR REPLACE INTO dataset_version_counter VALUES(?,?)',(p['sha256'],version))
            p={**p,'dataset_id':id,'version':version,'imported_at':now(),'batch_id':batch}
            db.execute('INSERT INTO dataset VALUES(?,?,?,?,?,?)',(id,version,p['sha256'],p['filename'],p['imported_at'],dumps(p)))
            db.execute('INSERT INTO import_batch VALUES(?,?,?)',(batch,id,p['imported_at']))
            db.execute('INSERT INTO import_file VALUES(?,?,?,?)',(batch,p['sha256'],p['filename'],data))
            orders={c['order']:c for c in p['cargo']}
            if p.get('contract')=='loading-unit-plan-v2':
                orders={}
                for c in p['cargo']:orders.setdefault(c['order'],dict(order=c['order'],cargo=[]))['cargo'].append(c)
            db.executemany('INSERT INTO imported_order VALUES(?,?,?)',[(id,k,dumps(v)) for k,v in orders.items()])
            for table,key in [('imported_cargo','cargo'),('imported_vehicle','vehicles')]:
                db.executemany(f'INSERT INTO {table} VALUES(?,?,?)',[(id,c['row'],dumps(c)) for c in p[key]])
            db.executemany('INSERT INTO import_issue VALUES(?,?)',[(id,dumps(i)) for i in p['issues']])
            return p
    def create_run(self,id):
        p=self.get(id)
        if not p['can_run']: raise ValueError('需双计划完整且无错误，才可创建运行')
        run=dict(id=uid('RUN'),dataset_id=id,status='未开始',created_at=now())
        snapshot=dumps(p)
        with self.db() as db:
            db.execute('INSERT INTO run VALUES(?,?,?,?)',tuple(run.values()))
            db.execute('INSERT INTO run_input_snapshot VALUES(?,?,?)',(run['id'],digest(snapshot.encode()),snapshot))
        return run

def serve(port=8612,db_path=None,ui_port=8611,*,with_ui=False,competition_only=False):
    store=Store(db_path or ROOT/'runtime/showcase.sqlite3')
    competition_only = competition_only or store.path.resolve() == (ROOT/'runtime/showcase.sqlite3').resolve()
    from warehouse import WarehouseStore
    from warehouse_api import route_get,route_post
    wstore=WarehouseStore(store.path.parent/'warehouse.sqlite3')
    from event_index import EventIndex
    event_index=EventIndex(store.path.parent/'event_index.sqlite3',store,wstore)
    wstore.event_index=event_index
    from dispatch_service import DispatchService
    from dispatch_config import strategies,preset
    dispatch=DispatchService(store,wstore)
    wstore.dispatch=dispatch
    from analysis_api import AnalysisAPI
    analysis_api=AnalysisAPI(store,wstore,event_index)
    wstore.invalidate_analysis=analysis_api.analysis._facts.cache_clear
    from loading_service import LoadingService
    loading_service=LoadingService(store,wstore)
    from archive_service import ArchiveService
    archive_service=ArchiveService(store.path,wstore.path)
    from archive_exports import ArchiveExports
    archive_exports=ArchiveExports(archive_service,root=store.path.parent/'exports/ui06' if db_path else None)
    from dataset_management import DatasetManagement
    datasets=DatasetManagement(store,dispatch.lock,exports_root=archive_exports.root)
    from run_management import RunManagementError,assert_active
    from workbench.competition.service import Competition
    from workbench.competition.input import SAMPLE,CONTRACT,WORKBENCH_POLICY,WORKBENCH_STRATEGY_NAME,ECONOMIC_RULE
    competition=Competition(store,wstore,datasets)
    class Handler(BaseHTTPRequestHandler):
        def failure(self,e):
            self.reply({'error':str(e),'code':getattr(e,'code',None),'run_ids':getattr(e,'run_ids',[]),'dataset_ids':getattr(e,'dataset_ids',[])},getattr(e,'status',400))
        def reply(self,obj,status=200,content_type='application/json; charset=utf-8',extra_headers=None):
            body=obj if isinstance(obj,bytes) else dumps(obj).encode()
            self.send_response(status); self.send_header('Content-Type',content_type); self.send_header('Content-Length',str(len(body)))
            for k,v in (extra_headers or {}).items():self.send_header(k,v)
            self.end_headers(); self.wfile.write(body)
        def do_GET(self):
            try:
                if with_ui and not self.path.startswith('/api/'):
                    from urllib.parse import urlsplit,unquote
                    import mimetypes
                    root=(ROOT/'dist').resolve()
                    name=unquote(urlsplit(self.path).path).lstrip('/') or 'index.html'
                    asset=(root/name).resolve()
                    if not asset.is_relative_to(root) or not asset.is_file():
                        return self.reply({'error':'页面文件不存在'},404)
                    return self.reply(asset.read_bytes(),content_type=mimetypes.guess_type(asset.name)[0] or 'application/octet-stream')
                replay_path = self.path.split('?', 1)[0]
                if replay_path in ('/api/research/joint-replay', '/api/research/joint-replay/catalog',
                                   '/api/research/joint-replay/view'):
                    from urllib.parse import parse_qs,urlsplit
                    from workbench.joint_research.replay import query
                    params={key:value[-1] for key,value in parse_qs(urlsplit(self.path).query).items()}
                    if replay_path.endswith('/view'):
                        from workbench.joint_research.replay_view import render
                        return self.reply(render(params), content_type='text/html; charset=utf-8',
                                          extra_headers={'Cache-Control':'no-store', 'X-Content-Type-Options':'nosniff'})
                    return self.reply(query({} if replay_path.endswith('/catalog') else params),
                                      extra_headers={'Cache-Control':'no-store'})
                if self.path=='/api/social-fleet/cost-contract':
                    from cost_social_fleet import bundle,sample
                    return self.reply({**bundle(),'sample':sample()})
                if self.path.startswith('/api/dataset-management/'):
                    from urllib.parse import urlparse,parse_qs,quote
                    url=urlparse(self.path);q={k:v[-1] for k,v in parse_qs(url.query).items()}
                    if url.path=='/api/dataset-management/catalog':return self.reply(datasets.catalog(visibility=q.get('visibility','active'),q=q.get('q',''),page=q.get('page',1)))
                    if url.path=='/api/dataset-management/operations':return self.reply(datasets.operations())
                    if url.path=='/api/dataset-management/original':
                        data,name=datasets.original(q['dataset_id']);return self.reply(data,content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',extra_headers={'Content-Disposition':"attachment; filename*=UTF-8''"+quote(name),'X-Content-Type-Options':'nosniff'})
                    return self.reply({'error':'接口不存在'},404)
                if self.path=='/api/strategies':
                    if competition_only:
                        return self.reply([dict(strategy_id=WORKBENCH_POLICY, strategy_version=WORKBENCH_POLICY,
                            name=WORKBENCH_STRATEGY_NAME, dispatch_rule=ECONOMIC_RULE, available=True)])
                    return self.reply([{**item, 'input_guide':strategy_input_guide(item['strategy_id'])}
                                       for item in strategies()])
                if self.path.startswith('/api/run-drafts/'):return self.reply(dispatch.draft(self.path.split('/')[3]))
                if self.path.startswith('/api/runs/'):
                    runid=self.path.split('/')[3];assert_active(store,runid);return self.reply(dispatch.get(runid))
                if self.path.split('?',1)[0]=='/api/archive/exports':return self.reply(archive_exports.history())
                if self.path.startswith('/api/archive/preview?'):
                    from urllib.parse import urlparse,parse_qs
                    q=parse_qs(urlparse(self.path).query);data,mime,name=archive_exports.preview(q['id'][0],q['file'][0]);return self.reply(data,content_type=mime,extra_headers={'X-Content-Type-Options':'nosniff'})
                if self.path.startswith('/api/archive/download?'):
                    from urllib.parse import urlparse,parse_qs,quote
                    q=parse_qs(urlparse(self.path).query);data,mime,name=archive_exports.download(q['id'][0],q['file'][0]);return self.reply(data,content_type=mime,extra_headers={'Content-Disposition':"attachment; filename*=UTF-8''"+quote(name),'X-Content-Type-Options':'nosniff'})
                if self.path.startswith('/api/archive/'):return self.reply(archive_service.get(self.path))
                if self.path.startswith('/api/loading/'):return self.reply(loading_service.route(self.path))
                if self.path.startswith('/api/analysis/'):
                    from urllib.parse import urlparse,parse_qs
                    scope={k:v[-1] for k,v in parse_qs(urlparse(self.path).query).items()}
                    with datasets.activity(scope.get('dataset_id'),scope.get('key')):return self.reply(analysis_api.get(self.path))
                if self.path.startswith('/api/events'):return self.reply(event_index.route(self.path))
                if self.path.startswith('/api/warehouse/'):return self.reply(route_get(self.path,store,wstore))
                if self.path=='/api/health': return self.reply(dict(app='showcase-ui01',port=port,status='ok',guide_version=1,seven_dock_version=None,
                    workspace_root=str(ROOT.resolve()),runtime_root=str(store.path.parent.resolve())))
                if self.path.split('?',1)[0]=='/api/template':
                    from urllib.parse import urlparse,parse_qs,quote
                    requested = parse_qs(urlparse(self.path).query,keep_blank_values=True).get('strategy',[])
                    if len(requested)>1 or (requested and requested[0] not in ('S1','COST_NATIVE','COST_V2')):
                        raise ValueError('模板策略须为 S1、COST_NATIVE 或 COST_V2')
                    strategy = requested[0] if requested else ''
                    return self.reply(template(strategy,parse_qs(urlparse(self.path).query).get('format',[''])[0]),
                        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                        extra_headers={'Content-Disposition':"attachment; filename*=UTF-8''"+quote('LoadAgent_三类打包装载单元_v2.xlsx' if parse_qs(urlparse(self.path).query).get('format')==['loading-unit-plan-v2'] else TEMPLATE_NAMES[strategy])})
                if self.path=='/api/cost-v2/site-profiles':
                    from workbench.cost_v2.site import available_profiles
                    return self.reply(available_profiles())
                if self.path=='/api/competition/template':
                    from urllib.parse import quote
                    return self.reply(SAMPLE.read_bytes(),content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',extra_headers={'Content-Disposition':"attachment; filename*=UTF-8''"+quote(SAMPLE.name)})
                if self.path=='/api/competition/datasets':return self.reply([d for d in store.datasets() if d['contract']==CONTRACT])
                if self.path=='/api/competition/state':return self.reply(competition.state())
                if self.path=='/api/datasets': return self.reply(store.datasets())
                if self.path.startswith('/api/datasets/'): return self.reply(store.get(self.path.split('/')[-1]))
                if self.path=='/api/runs':
                    return self.reply(dispatch.runs())
                self.reply({'error':'接口不存在'},404)
            except (ValueError,KeyError) as e: self.failure(e)
        def do_PATCH(self):
            if not (self.path.startswith('/api/run-drafts/') or self.path.startswith('/api/runs/') and self.path.endswith('/metadata')):return self.reply({'error':'接口不存在'},404)
            return self.do_POST()
        def do_POST(self):
            try:
                if self.headers.get('Origin') not in (None,f'http://127.0.0.1:{ui_port}',f'http://localhost:{ui_port}'): return self.reply({'error':'来源不允许'},403)
                length=int(self.headers.get('Content-Length',0))
                if length>24*1024*1024: raise ValueError('请求超过限制')
                body=json.loads(self.rfile.read(length))
                if competition_only and (self.path in ('/api/runs','/api/run-drafts','/api/dispatch/compatibility')
                        or self.path.startswith('/api/run-drafts/')
                        or self.path.startswith('/api/runs/') and self.path.endswith('/start')):
                    raise RunManagementError('请通过「任务管理 → 新建任务」运行成本驱动的动态集货配载')
                if self.path=='/api/competition/start':
                    with datasets.activity(body.get('dataset_id')):return self.reply(competition.start(body),202)
                if self.path=='/api/competition/save':
                    with datasets.activity(competition.state().get('dataset_id')):return self.reply(competition.save(body),201)
                if self.path=='/api/competition/discard':return self.reply(competition.discard(body['id']))
                if self.path=='/api/competition/sample':return self.reply({'dataset_id':competition.sample()})
                if self.path=='/api/competition/import':
                    data=base64.b64decode(body['base64'],validate=True)
                    p=parse(data,body['filename'])
                    if p['contract']!=CONTRACT:raise ValueError('请使用四方向实验订单模板')
                    return self.reply({'dataset_id':store.save(p,data,'existing')['dataset_id']})
                if self.path=='/api/social-fleet/seven-run':
                    return self.reply({'error':'七月台候选策略已封存，比赛期间暂停新建任务。'},409)
                if self.path=='/api/social-fleet/cost-preview':
                    from cost_social_fleet import calculate,read_snapshot
                    return self.reply(read_snapshot(body) if body.get('schema')=='social-fleet-cost-result-v1' else calculate(body))
                if self.path=='/api/social-fleet/cost-export':
                    from cost_social_fleet_exports import export
                    kind=body.get('format','json')
                    data,mime=export(body['input'],kind,body.get('result_hash'))
                    return self.reply(data,content_type=mime,extra_headers={'Content-Disposition':f'attachment; filename="social-fleet-cost.{kind}"','X-Content-Type-Options':'nosniff'})
                if self.path=='/api/dispatch/compatibility':
                    from dispatch_config import compatibility
                    if body.get('dataset_id'):
                        plan=store.get(body['dataset_id'])
                    else:
                        data=base64.b64decode(body['base64'],validate=True)
                        plan=json.loads(dumps(parse(data,body['filename'])))
                    return self.reply(compatibility(plan))
                if self.path.startswith('/api/dataset-management/'):
                    action=self.path.rsplit('/',1)[-1]
                    if action in ('trash','restore'):return self.reply(datasets.set_trashed(body,trashed=action=='trash'))
                    if action=='impact':return self.reply(datasets.impact(body))
                    if action=='purge':
                        result=datasets.purge(body);analysis_api.analysis._facts.cache_clear();archive_service.analysis._facts.cache_clear();return self.reply(result)
                    if action=='retry-cleanup':return self.reply(datasets.cleanup(body['operation_id']))
                    return self.reply({'error':'接口不存在'},404)
                if self.command=='PATCH' and self.path.startswith('/api/runs/') and self.path.endswith('/metadata'):return self.reply(dispatch.management.update(self.path.split('/')[3],body))
                if self.path in ('/api/runs/trash','/api/runs/restore'):return self.reply(dispatch.management.set_trashed(body,trashed=self.path.endswith('/trash')))
                if self.path=='/api/run-drafts':return self.reply(dispatch.new_draft(body),201)
                if self.path.startswith('/api/run-drafts/'):
                    did=self.path.split('/')[3]
                    if self.path.endswith('/preflight'):return self.reply(dispatch.check(did))
                    if self.path.endswith('/site-profile'):
                        return self.reply(dispatch.apply_site_profile(did,body.get('profile_id'),simulation_confirmed=body.get('simulation_confirmed',False)))
                    if self.path.endswith('/preset'):
                        d=dispatch.draft(did)
                        if d['strategy_id'] not in ('COST_NATIVE','COST_V2'):raise ValueError('该预设仅供COST使用')
                        return self.reply(dispatch.update_draft(did,{'config':preset(store.get(d['dataset_id']), d['strategy_id'])}))
                    return self.reply(dispatch.update_draft(did,body))
                if self.path.startswith('/api/runs/') and self.path.endswith('/start'):
                    gate=competition.gate()
                    if not gate:raise RunManagementError('已有策略正在计算')
                    try:return self.reply(dispatch.start(self.path.split('/')[3],body),202)
                    finally:gate.close()
                if self.path=='/api/archive/export':
                    with datasets.activity(body.get('dataset_id'),body.get('key')):return self.reply(archive_exports.create(body))
                if self.path=='/api/analysis/chat':
                    from dataset_management import assert_dataset_active
                    assert_dataset_active(store,body.get('dataset_id'))
                    assert_active(store,body.get('key'))
                    self.send_response(200);self.send_header('Content-Type','application/x-ndjson; charset=utf-8');self.send_header('Cache-Control','no-cache');self.send_header('Connection','close');self.end_headers()
                    def emit(event):
                        try:self.wfile.write((dumps(event)+'\n').encode());self.wfile.flush();return True
                        except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):return False
                    try:
                        with datasets.activity(body.get('dataset_id'),body.get('key')):analysis_api.agent.chat(body,emit)
                    except Exception:
                        emit({'type':'error','message':'当前分析请求无效或仍在生成，请稍后重试。'})
                        emit({'type':'done','state':'error','evidence':[]})
                    self.close_connection=True;return
                if self.path.startswith('/api/analysis/'):
                    with datasets.activity(body.get('dataset_id'),body.get('key')):return self.reply(analysis_api.post(self.path,body))
                if self.path.startswith('/api/warehouse/'):
                    with datasets.activity(body.get('dataset_id'),body.get('key') or body.get('run_id')):return self.reply(route_post(self.path,body,store,wstore))
                if self.path in ('/api/preview','/api/import'):
                    data=base64.b64decode(body['base64'],validate=True); p=parse(data,body['filename'])
                    if self.path=='/api/preview':
                        p['duplicates']=[d for d in store.datasets(include_trashed=True) if d['sha']==p['sha256']]; return self.reply(p)
                    return self.reply(store.save(p,data,body.get('choice')))
                if self.path=='/api/runs': return self.reply(dispatch.create(body),201)
                self.reply({'error':'接口不存在'},404)
            except Exception as e: self.failure(e)
    ThreadingHTTPServer(('127.0.0.1',port),Handler).serve_forever()

if __name__=='__main__':
    parser=argparse.ArgumentParser(); parser.add_argument('--port',type=int,default=8612); parser.add_argument('--db'); parser.add_argument('--ui-port',type=int,default=8611); parser.add_argument('--with-ui',action='store_true'); parser.add_argument('--competition-only',action='store_true'); args=parser.parse_args(); serve(args.port,args.db,args.ui_port,with_ui=args.with_ui,competition_only=args.competition_only)
