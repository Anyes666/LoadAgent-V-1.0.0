"""Local-only business exports. Source databases stay read-only."""
import base64,csv,hashlib,html,io,json,re,threading,uuid
from datetime import datetime,timezone,timedelta
from pathlib import Path
from urllib.parse import quote
from zipfile import ZipFile,ZIP_DEFLATED
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Font,PatternFill,Alignment
from archive_service import text,time_text

ROOT=Path(__file__).resolve().parent
TZ=timezone(timedelta(hours=8));PDF_LOCK=threading.Lock()
SHEETS=[('overview','运行概览'),('orders','订单明细'),('cargo','货物明细'),('vehicles','车辆明细'),('placements','装载位置明细'),('events','作业事件'),('quality','数据质量'),('metrics','指标汇总')]
CSV_CATEGORIES={'orders','cargo','vehicles','placements','events'}
def now():return datetime.now(TZ).isoformat(timespec='seconds')
def filename(v):
    original=str(v);clean=re.sub(r'[^\w\-\u4e00-\u9fff]+','_',original)[:90] or '资料'
    return clean if clean==original else clean+'_'+hashlib.sha256(original.encode()).hexdigest()[:8]
def cell_text(v):return text(v) if v is not None else '未提供'
def csv_bytes(rows):
    out=io.StringIO(newline='');fields=list(dict.fromkeys(k for r in rows for k in r))
    writer=csv.writer(out,quoting=csv.QUOTE_ALL);writer.writerow(fields or ['说明'])
    if not rows:writer.writerow(['当前范围没有已保存记录'])
    for row in rows:
        values=[]
        for k in fields:
            v=row.get(k);v='' if v is None else json.dumps(v,ensure_ascii=False) if isinstance(v,(list,dict)) else v
            if isinstance(v,str) and v.startswith(('=','+','-','@','\t','\r')):v="'"+v
            values.append(v)
        writer.writerow(values)
    return b'\xef\xbb\xbf'+out.getvalue().encode('utf8')
def excel_bytes(service,b):
    wb=Workbook(write_only=True)
    for category,title in SHEETS:
        ws=wb.create_sheet(title);ws.freeze_panes='A2';rows=service.rows(b,category);headers=list(dict.fromkeys(k for r in rows for k in r)) or ['说明']
        for i,k in enumerate(headers,1):
            from openpyxl.utils import get_column_letter
            ws.column_dimensions[get_column_letter(i)].width=min(42,max(17,len(k)*1.7))
        header=[]
        for k in headers:
            c=WriteOnlyCell(ws,k);c.fill=PatternFill('solid',fgColor='1358E8');c.font=Font(name='Microsoft YaHei',color='FFFFFF',bold=True);c.alignment=Alignment(wrap_text=True);header.append(c)
        ws.append(header)
        for r in rows:
            cells=[]
            for k in headers:
                v=r.get(k);v=json.dumps(v,ensure_ascii=False) if isinstance(v,(list,dict)) else v;c=WriteOnlyCell(ws,v)
                if isinstance(v,str):c.data_type='s';c.number_format='@'
                elif isinstance(v,(int,float)):c.number_format='0.###'
                c.font=Font(name='Microsoft YaHei',size=11);cells.append(c)
            ws.append(cells)
        if not rows:ws.append(['当前范围没有已保存记录'])
        ws.auto_filter.ref=f'A1:{__import__("openpyxl").utils.get_column_letter(len(headers))}{max(1,len(rows)+1)}'
    out=io.BytesIO();wb.save(out);return out.getvalue()

def table(rows,columns):
    esc=lambda v:html.escape(cell_text(v))
    return '<table><thead><tr>'+''.join('<th>'+esc(c)+'</th>' for c in columns)+'</tr></thead><tbody>'+(''.join('<tr>'+''.join('<td>'+esc(r.get(c))+'</td>' for c in columns)+'</tr>' for r in rows) or f'<tr><td colspan="{len(columns)}">当前范围未提供</td></tr>')+'</tbody></table>'
def report_html(service,b,vehicle_id=None):
    esc=lambda v:html.escape(cell_text(v));s=b['summary'];vehicles=b['vehicles']
    if vehicle_id:vehicles=[v for v in vehicles if v['vehicle_id']==vehicle_id]
    title='单车装载报告' if vehicle_id and vehicles[0]['placements'] else '车辆计划报告' if vehicle_id else '综合运行报告'
    bits=[f'<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>{esc(title)}</title><style>@page{{size:A4 landscape;margin:16mm 12mm}}body{{font-family:"Microsoft YaHei","SimSun",sans-serif;color:#243f62;font-size:11px;line-height:1.7}}h1{{font-size:25px;color:#1358e8;margin-bottom:6px}}h2{{break-after:avoid; font-size:17px;border-bottom:2px solid #dce7f6;padding-top:15px}}h3{{break-after:avoid;font-size:13px}}p{{margin:6px 0}}table{{border-collapse:collapse;width:100%;margin:8px 0 15px;table-layout:auto}}th{{background:#edf3fc;color:#3c6393;font-size:10px}}th,td{{border:1px solid #e0e7f1;padding:5px;word-break:break-all;text-align:left;vertical-align:top}}thead{{display:table-header-group}}tr{{break-inside:avoid}}.meta{{color:#7186a3}}.note{{padding:9px;background:#f4f7fc;border-left:3px solid #6099ec}}</style><body><h1>LoadAgent · {esc(title)}</h1><p class="meta">生成时间 {esc(now())} · 北京时间UTC+08:00</p><p class="note">{esc(b["source_label"])} · 规划结果与仿真回放。模拟生成尺寸逐件标记，实际运输完成信息未提供。</p><h2>运行概况</h2>']
    info=[{'项目':k,'内容':v} for k,v in [('运行编号',b['run_id'] or '数据集预览'),('数据集编号',b['dataset_id']),('数据集名称',b['filename']),('数据集版本',b['version']),('数据来源',b['source_label']),('策略',s.get('strategy')),('保存状态',b['status']),('结果状态',b['result_status']),('导入时间',b['imported_at']),('运行创建时间',(b['run'] or {}).get('created_at')),('保存模型时间范围',str(time_text(b['model_start']))+' ～ '+str(time_text(b['model_end']))),('当前回放时间',time_text(b['cursor']))]]
    bits.append(table(info,['项目','内容']));bits.append('<h2>运行结果统计</h2>');bits.append(table(service.rows(b,'metrics'),['指标','数值','口径']))
    bits.append('<h2>车辆与装载明细</h2>')
    if not vehicles:bits.append('<p>当前档案没有车辆计划及装载结果。</p>')
    for v in vehicles:
        vv=v['vehicle'];st=v['statistics'];bits.append('<h3>车辆 '+esc(v['vehicle_id'])+'</h3>');bits.append(table([{'车型':vv['type'],'内部尺寸（m）':vv['inner_m'],'最大载重（kg）':vv['max_weight'],'声明最大容积（m³）':vv['max_volume'],'车厢几何容积（m³）':vv['geometry_volume'],'有效容积（m³）':vv['effective_volume'],'计划装载（件）':st['planned_units'],'计划重量（kg）':st['weight'],'计划体积（m³）':st['volume'],'计划仿真离场':time_text(vv['departure'])}],['车型','内部尺寸（m）','最大载重（kg）','声明最大容积（m³）','车厢几何容积（m³）','有效容积（m³）','计划装载（件）','计划重量（kg）','计划体积（m³）','计划仿真离场']))
        ratios=[{'指标':'载重利用率（%）','数值':st['weight']/vv['max_weight']*100 if st['weight'] is not None and vv['max_weight'] else None},{'指标':'容积利用率（%）','数值':st['volume']/vv['effective_volume']*100 if st['volume'] is not None and vv['effective_volume'] else None}];bits.append(table(ratios,['指标','数值']));bits.append('<p>'+esc(st['dimension_source'])+'；最小角为车厢坐标，X=0后门，长X/宽Y/高Z。</p>')
        rows=[{'序号':p['load_seq'],'订单号':p['order_id'],'货物ID':p['cargo_id'],'物理件编号':p['physical_id'],'单件重量（kg）':p['weight'],'单件体积（m³）':p['volume'],'最小角（m）':p['position_m'],'放置尺寸（m）':p['size_m'],'朝向':p['orientation'],'规划放置时间':time_text(p['end']),'尺寸来源': '模拟生成尺寸' if p['dimension_source']=='synthetic' else p['dimension_source']} for p in v['placements']];bits.append(table(rows,['序号','订单号','货物ID','物理件编号','单件重量（kg）','单件体积（m³）','最小角（m）','放置尺寸（m）','朝向','规划放置时间','尺寸来源']))
        if v['issues']:bits.append('<p>数据说明：'+esc('；'.join(v['issues']))+'</p>')
    events=service.rows(b,'events')
    if vehicle_id:
        ids={p['cargo_id'] for v in vehicles for p in v['placements']};events=[e for e in events if e['关联车辆']==vehicle_id or e['关联货物'] in ids]
    bits.append('<h2>作业事件（按保存顺序）</h2>');bits.append(table(events,['事件时间（北京时间）','事件类型','作业对象','关联订单','关联货物','关联车辆','事件描述','事件来源']))
    bits.append('<h2>数据质量与来源</h2>');bits.append(table(service.rows(b,'quality'),['检查项','状态','数量','依据']));bits.append('<h2>结果说明</h2><p>装载序号只用于逐件回放，空间摆放读取已保存的装载位置。入厢轨迹未保存时，仅在原位置逐件呈现。</p><p class="meta">输入快照 '+esc(b['input_sha'])+'</p></body></html>');return ''.join(bits)
def pdf_bytes(document):
    from playwright.sync_api import sync_playwright
    with PDF_LOCK,sync_playwright() as p:
        browser=p.chromium.launch(channel='chrome',headless=True)
        try:
            ctx=browser.new_context(offline=True);ctx.route('**/*',lambda route:route.abort());page=ctx.new_page();page.set_content(document,wait_until='load',timeout=60000)
            return page.pdf(format='A4',landscape=True,print_background=True,display_header_footer=True,header_template='<span></span>',footer_template='<div style="font-size:8px;width:100%;text-align:center;color:#789">LoadAgent · <span class="pageNumber"></span> / <span class="totalPages"></span></div>',margin={'top':'16mm','bottom':'16mm','left':'12mm','right':'12mm'})
        finally:browser.close()

class ArchiveExports:
    def __init__(self,service,root=None):self.service=service;self.root=Path(root or ROOT/'exports/ui06')
    def history(self):
        if not self.root.exists():return {'items':[]}
        items=[];active_datasets={d['id'] for d in self.service.store.datasets()}
        for directory in self.root.iterdir():
            record=directory/'export_record.json'
            if directory.is_dir() and re.fullmatch('[a-f0-9]{32}',directory.name) and record.exists():
                r=json.loads(record.read_text(encoding='utf8'))
                from run_management import run_metadata
                from dataset_management import dataset_for_key
                dataset=r.get('dataset_id') or dataset_for_key(self.service.store,r.get('run_id') or r.get('key'))
                if dataset in active_datasets and not run_metadata(self.service.store,r.get('run_id'))['trashed_at']:items.append(r)
        return {'items':sorted(items,key=lambda r:r['created_at'],reverse=True)}
    def create(self,body):
        kind=body.get('kind');category=body.get('category');vehicle=body.get('vehicle_id')
        if kind not in ('pdf','xlsx','csv','html','zip'):raise ValueError('导出格式不可用')
        if kind=='csv' and category not in CSV_CATEGORIES:raise ValueError('明细类别不可用')
        b=self.service.bundle(body['dataset_id'],body['key']);v=next((v for v in b['vehicles'] if v['vehicle_id']==vehicle),None) if vehicle else None
        if vehicle and v is None:raise ValueError('车辆不属于当前运行')
        if kind=='html' and (v is None or v['mode']!='spatial'):raise ValueError('当前车辆缺少可验证的空间坐标，无法导出三维结构')
        job=uuid.uuid4().hex;folder=self.root/job;folder.mkdir(parents=True);prefix=filename(b['run_id'] or b['key']);created=now();files=[];missing=[]
        def write(name,data,purpose):
            path=folder/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data);files.append({'name':name,'purpose':purpose,'sha256':hashlib.sha256(data).hexdigest(),'bytes':len(data),'url':'/api/archive/download?id='+job+'&file='+quote(name)})
        record=dict(id=job,run_id=b['run_id'],dataset_id=b['dataset_id'],key=b['key'],source_label=b['source_label'],filename=b['filename'],created_at=created,status='生成中',files=[])
        try:
            if kind=='pdf':write(prefix+('_'+filename(vehicle) if vehicle else '')+'.pdf',pdf_bytes(report_html(self.service,b,vehicle)),'单车报告' if vehicle else '综合运行报告')
            elif kind=='xlsx':write(prefix+'.xlsx',excel_bytes(self.service,b),'八表业务明细')
            elif kind=='csv':write(prefix+'_'+category+'.csv',csv_bytes(self.service.rows(b,category)),'业务明细')
            elif kind=='html':write(prefix+'_'+filename(vehicle)+'.html',self.offline(b,v),'独立交互式三维装载')
            else:
                write('运行报告.pdf',pdf_bytes(report_html(self.service,b)),'综合运行报告');write('运行明细.xlsx',excel_bytes(self.service,b),'八表业务明细')
                for v0 in b['vehicles']:
                    ident=filename(v0['vehicle_id']);suffix='装载报告' if v0['placements'] else '车辆计划报告';write('车辆报告/'+ident+'.pdf',pdf_bytes(report_html(self.service,b,v0['vehicle_id'])),suffix)
                    if v0['mode']=='spatial':write('三维仿真/'+ident+'.html',self.offline(b,v0),'独立交互式三维')
                    else:missing.append('车辆'+v0['vehicle_id']+'未提供可验证三维坐标')
                for cat in sorted(CSV_CATEGORIES):write('数据明细/'+cat+'.csv',csv_bytes(self.service.rows(b,cat)),'业务明细')
                manifest={'schema':'loadagent-offline-delivery-v1','dataset_id':b['dataset_id'],'run_id':b['run_id'],'key':b['key'],'exported_at':created,'source_kind':b['source_kind'],'source_label':b['source_label'],'strategy':b['summary'].get('strategy'),'input_sha':b['input_sha'],'scope':'当前选择的保存档案','semantics':'规划装载结果与仿真事件；模拟尺寸逐件标记','available':{k:b['summary'].get(k) for k in ('orders','cargo_records','physical_units','vehicles','placements','event_count')},'missing':missing+[k+'未提供' for k,v0 in b['costs'].items() if v0 is None],'files':[{k:v0 for k,v0 in f.items() if k!='url'} for f in files]}
                write('manifest.json',json.dumps(manifest,ensure_ascii=False,indent=2).encode(),'文件清单与数据范围')
                archive=io.BytesIO()
                with ZipFile(archive,'w',ZIP_DEFLATED) as z:
                    for f0 in files:z.write(folder/f0['name'],arcname=prefix+'/'+f0['name'])
                write(prefix+'.zip',archive.getvalue(),'完整运行资料包')
            record.update(status='已生成',files=files);(folder/'export_record.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf8');target=files[-1];return {**target,'filename':target['name'],'id':job}
        except Exception:
            record.update(status='导出失败',message='导出未完成，请重试或检查本地导出依赖。');(folder/'export_record.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf8');raise ValueError(record['message']) from None
    def offline(self,b,v):
        js=ROOT/'assets/offline/viewer.js';css=ROOT/'assets/offline/viewer.css'
        if not js.exists() or not css.exists():raise ValueError('独立三维资源尚未构建')
        # Public projection only. Event navigation targets and internal source references are omitted.
        clean={k:v[k] for k in ('schema','dataset_id','key','vehicle_id','strategy','source_label','mode','coordinate_contract','vehicle','statistics')}
        fields=('id','physical_id','cargo_id','order_id','waybill','destination','lane','quantity','weight','volume','dimension_source','load_seq','position_m','size_m','scene_center_m','scene_size_m','orientation','start','end')
        clean['placements']=[{**{k:p[k] for k in fields},**({'loading_unit':p['loading_unit']} if p.get('loading_unit') else {})} for p in v['placements']]
        data=json.dumps({'schema':'loadagent-single-file-viewer-v1','dataset_id':b['dataset_id'],'run_id':b['run_id'],'filename':b['filename'],'exported_at':now(),'vehicle':clean},ensure_ascii=False,allow_nan=False).replace('<',chr(92)+'u003c')
        script=js.read_text(encoding='utf8').replace('</script','<'+chr(92)+'/script');style=css.read_text(encoding='utf8').replace('</style','<'+chr(92)+'/style')
        return ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; script-src \'unsafe-inline\'; style-src \'unsafe-inline\'; img-src data: blob:; connect-src \'none\'; font-src data:; base-uri \'none\'; form-action \'none\'; object-src \'none\'"><title>LoadAgent · 独立三维装载档案</title><style>'+style+'</style></head><body><div id="root"></div><script id="archive-data" type="application/json">'+data+'</script><script>'+script+'</script></body></html>').encode('utf8')
    def preview(self,job,name):
        data,mime,filename0=self.download(job,name)
        if not name.endswith('.xlsx'):return data,mime,filename0
        from openpyxl import load_workbook
        wb=load_workbook(io.BytesIO(data),read_only=True,data_only=False);pieces=['<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>Excel业务报告预览</title><style>body{font:13px Microsoft YaHei,sans-serif;color:#31547f;background:#f5f7fb;padding:24px}select{padding:8px;border:1px solid #cfdef3;color:#31547f;background:white}table{border-collapse:collapse;background:white;width:100%;margin-top:18px;white-space:nowrap}td,th{border:1px solid #e1e9f4;padding:10px;text-align:left}th{background:#eaf2ff}section{overflow:auto}small{color:#8397b1}</style><h1>Excel业务报告预览</h1><p>'+html.escape(filename0)+'</p><label>工作表 <select aria-label="导出工作表" onchange="document.querySelectorAll(\'section\').forEach((n,i)=>n.hidden=i!==Number(this.value))">']
        for i,ws in enumerate(wb):pieces.append(f'<option value="{i}">'+html.escape(ws.title)+'</option>')
        pieces.append('</select></label><p><small>直接读取已生成工作簿；每表预览前100条，完整记录保存在下载文件中。</small></p>')
        for i,ws in enumerate(wb):
            iterator=ws.iter_rows(values_only=True);cols=[str(c or '') for c in next(iterator,())];rows=[]
            for row in iterator:
                rows.append(dict(zip(cols,row)))
                if len(rows)>=100:break
            pieces.append('<section'+(' hidden' if i else '')+'><h2>'+html.escape(ws.title)+'</h2>'+table(rows,cols)+'</section>')
        wb.close();pieces.append('</html>');return ''.join(pieces).encode('utf8'),'text/html; charset=utf-8',filename0+'.html'
    def download(self,job,name):
        if not re.fullmatch('[a-f0-9]{32}',job):raise ValueError('下载记录不存在')
        folder=(self.root/job).resolve()
        from dataset_management import DatasetError,assert_dataset_active
        if not (folder/'export_record.json').exists():raise DatasetError('下载记录不存在或已永久删除',code='EXPORT_NOT_FOUND',status=404)
        record=json.loads((folder/'export_record.json').read_text(encoding='utf8'))
        from run_management import assert_active
        from dataset_management import dataset_for_key
        assert_dataset_active(self.service.store,record.get('dataset_id') or dataset_for_key(self.service.store,record.get('run_id') or record.get('key')))
        assert_active(self.service.store,record.get('run_id') or record.get('key'))
        entry=next((f for f in record['files'] if f['name']==name),None)
        if not entry:raise ValueError('文件不在导出清单中')
        path=(folder/name).resolve()
        if folder not in path.parents:raise ValueError('文件路径无效')
        if not path.is_file():raise ValueError('文件已不可用，请重新导出')
        data=path.read_bytes()
        if hashlib.sha256(data).hexdigest()!=entry['sha256']:raise ValueError('导出文件校验失败，请重新生成')
        mime={'.pdf':'application/pdf','.xlsx':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet','.csv':'text/csv; charset=utf-8','.html':'text/html; charset=utf-8','.zip':'application/zip','.json':'application/json'}[path.suffix]
        return data,mime,path.name
