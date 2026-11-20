"""UI06: headed Chrome, real downloads, offline file playback, read-only hashes."""
import json,hashlib,io,csv,re,shutil,copy,base64
from pathlib import Path
from datetime import datetime
from zipfile import ZipFile
from openpyxl import load_workbook
from pypdf import PdfReader
from playwright.sync_api import sync_playwright,expect
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'acceptance'/('UI06_BROWSER_'+datetime.now().strftime('%Y%m%d_%H%M%S'));OUT.mkdir();DATA='DS-76ae80d79402';RUN='RUN-6fc2a100e1a6';BASE='http://127.0.0.1:8611';checks=[];errors=[];posts=[]
def hashes():return {f:hashlib.sha256((ROOT/'runtime'/f).read_bytes()).hexdigest() for f in ['showcase.sqlite3','warehouse.sqlite3','event_index.sqlite3','agent.sqlite3']}
with sync_playwright() as p:
 browser=p.chromium.launch(channel='chrome',headless=False);ctx=browser.new_context(viewport={'width':1440,'height':900},accept_downloads=True);page=ctx.new_page();page.on('pageerror',lambda e:errors.append(str(e)));page.on('request',lambda r:posts.append(r.url) if r.method=='POST' else None)
 # Passive navigation to the existing warehouse must not save progress during this read-only acceptance.
 ctx.route('**/api/warehouse/progress',lambda r:r.fulfill(json={'saved':True}))
 before=hashes()
 def shot(name):page.screenshot(path=str(OUT/(name+'.png')),full_page=True)
 def open_archive():page.goto(f'{BASE}/#page-5?dataset={DATA}&key={RUN}');page.get_by_role('tab',name='运行记录',exact=True).click();page.get_by_role('tab',name='运行概览',exact=True).click();expect(page.locator('.archive-detail')).to_contain_text('规划结果已保存',timeout=30000)
 def tab(name):page.get_by_role('tab',name=name,exact=True).click()
 def reset():page.locator('.archive-filters').get_by_role('button',name='重置',exact=True).click();expect(page.locator('.archive-run-scroll tbody tr')).to_have_count(3)
 def query():page.locator('.archive-filters').get_by_role('button',name='查询',exact=True).click()
 def download(button,name):
  with page.expect_response(lambda r:r.request.method=='POST' and r.url.endswith('/api/archive/export'),timeout=120000) as response,page.expect_download(timeout=120000) as downloading:button.click()
  d=downloading.value;path=OUT/name;d.save_as(path);meta=response.value.json();assert response.value.ok,meta;return path,meta
 try:
  open_archive();expect(page.locator('.archive-run-scroll tbody tr')).to_have_count(3);shot('01_archive_1440');catalog=page.request.get(BASE+'/api/archive/catalog').json();assert catalog['stats']['runs']==3;assert all(r['status']=='未开始' for r in catalog['items']);checks.append('全部3个真实Run均展示，原保存状态和规划结果状态分列')
  for querytext,count in [(RUN,1),('000001',3),('V0001',3),('not-found',0)]:page.get_by_label('搜索运行档案').fill(querytext);query();expect(page.locator('.archive-run-scroll tbody tr')).to_have_count(count)
  reset();page.get_by_label('档案策略筛选').select_option('S1');query();expect(page.locator('.archive-run-scroll tbody tr')).to_have_count(1);reset();page.get_by_label('档案开始日期').fill('2099-01-01');query();expect(page.locator('.archive-run-scroll tbody tr')).to_have_count(0);reset();page.get_by_label('档案状态筛选').select_option('未开始');page.get_by_label('档案数据类型').select_option('SYNTHETIC_DEMO');query();expect(page.locator('.archive-run-scroll tbody tr')).to_have_count(3);reset();checks.append('Run/订单/车辆搜索、日期/状态/策略/来源筛选与重置')
  other=next(r for r in catalog['items'] if r['id']!=RUN);page.locator('.archive-run-scroll tr').filter(has_text=other['id']).click();expect(page.locator('.archive-detail')).to_contain_text(other['id']);expect(page.locator('.archive-detail')).to_contain_text('仓储预览已保存');page.locator('.archive-run-scroll tr').filter(has_text=RUN).click();expect(page.locator('.archive-detail')).to_contain_text('规划结果已保存');detail=page.request.get(f'{BASE}/api/archive/detail?dataset_id={DATA}&key={RUN}').json();assert detail['summary']['orders']==3 and detail['summary']['physical_units']==17 and detail['summary']['placements']==17 and detail['summary']['event_count']==57;assert detail['summary']['completed_simulation_units']==0;page.locator('.archive-detail-scroll').evaluate('(n)=>n.scrollTop=550');shot('02_run_details');checks.append('真实多Run切换与独立快照，3单/17件/17位置/57事件和完成仿真0件分开')
  tab('车辆装载');expect(page.locator('.archive-mini-table tbody tr')).to_have_count(17);expect(page.locator('.archive-detail')).to_contain_text('170 kg / 17 m³');shot('03_vehicle_archive');page.get_by_role('button',name='查看三维装载 ↗',exact=True).click();expect(page.get_by_label('装载车辆选择')).to_have_value('V0001');expect(page.get_by_label('交互式三维车厢')).to_be_visible();page.go_back();expect(page.locator('.archive-detail')).to_contain_text(RUN,timeout=30000);checks.append('车辆17条真实装序、重量体积及向UI05传递Dataset/Run/Vehicle')
  tab('作业事件');expect(page.get_by_test_id('archive-data-count')).to_have_text('57');page.get_by_label('档案关联车辆').fill('V0001');page.get_by_label('档案关联订单').fill('000001');expect(page.get_by_test_id('archive-data-count')).not_to_have_text('57');page.locator('.archive-business-table tbody tr').first.click();expect(page.locator('.archive-record')).to_contain_text('事件ID');shot('04_event_archive');page.get_by_role('button',name='查看关联事件 ↗',exact=True).click();expect(page.locator('.events-table-scroll tr.selected')).to_have_count(1,timeout=30000);page.go_back();expect(page.locator('.archive-detail')).to_contain_text(RUN,timeout=30000);checks.append('事件按保存时刻查询，车辆/订单联合筛选及UI03精确导航')
  tab('数据质量');expect(page.locator('.archive-detail')).to_contain_text('模拟生成尺寸');expect(page.locator('.archive-detail')).not_to_contain_text('synthetic。');shot('05_quality');tab('报告导出')
  pdf,pdfmeta=download(page.get_by_role('button',name=re.compile('综合运行报告')),'运行报告.pdf');reader=PdfReader(pdf);content='\n'.join(pg.extract_text() for pg in reader.pages);assert RUN in content and '综合运行报告' in content and '000001' in content and '模拟生成尺寸' in content
  xlsx,xmeta=download(page.get_by_role('button',name=re.compile('详细业务数据')),'运行明细.xlsx');wb=load_workbook(xlsx);assert len(wb.sheetnames)==8 and wb['订单明细']['A2'].value=='000001' and wb['订单明细']['A2'].data_type=='s';assert wb['装载位置明细'].max_row==18 and wb['作业事件'].max_row==58;assert wb['订单明细']['F2'].value is None
  csvfile,_=download(page.get_by_role('button',name='订单 CSV ↓',exact=True),'orders.csv');orders=list(csv.DictReader(io.StringIO(csvfile.read_text(encoding='utf-8-sig'))));assert len(orders)==3 and orders[0]['订单号']=='000001'
  vehiclepdf,_=download(page.get_by_role('button',name=re.compile('当前车辆报告')),'V0001.pdf');assert 'V0001' in ''.join(p.extract_text() for p in PdfReader(vehiclepdf).pages)
  offline,hmeta=download(page.get_by_role('button',name=re.compile('独立交互式三维')),'V0001.html');archive,zmeta=download(page.get_by_role('button',name=re.compile('导出本次运行完整资料包')),'完整资料包.zip');shot('06_report_exports')
  with ZipFile(archive) as z:
   names=z.namelist();manifest=json.loads(z.read(RUN+'/manifest.json'));assert manifest['run_id']==RUN and manifest['dataset_id']==DATA;assert RUN+'/三维仿真/V0001.html' in names
   for f in manifest['files']:assert hashlib.sha256(z.read(RUN+'/'+f['name'])).hexdigest()==f['sha256']
   for n in names:
    data=z.read(n);assert not re.search(rb'sk-[a-zA-Z0-9]{20,}',data)
   assert len(PdfReader(io.BytesIO(z.read(RUN+'/运行报告.pdf'))).pages)>1
   assert all(r['运行编号']==RUN for r in csv.DictReader(io.StringIO(z.read(RUN+'/数据明细/cargo.csv').decode('utf-8-sig'))))
  checks.append('Chrome真实下载PDF、单车PDF、八表Excel、CSV、单文件HTML和ZIP；中文、前导零、空运费、全部17位置与57事件、manifest SHA一致且无密钥')
  preview=ctx.new_page();preview.goto(pdf.resolve().as_uri());preview.wait_for_timeout(1300);preview.screenshot(path=str(OUT/'07_pdf_native.png'));preview.goto(BASE+xmeta['url'].replace('/download?','/preview?'));expect(preview.get_by_label('导出工作表')).to_be_visible();preview.get_by_label('导出工作表').select_option('1');expect(preview.locator('section:not([hidden])')).to_contain_text('000001');preview.screenshot(path=str(OUT/'08_excel_readback.png'));preview.close();checks.append('PDF由Chrome原生查看，Excel在Chrome直接读取生成文件进行逐Sheet预览')
  # A transferred file in an otherwise empty directory: no workbench or external network can be reached.
  transferred=OUT/'另一台电脑资料';transferred.mkdir();standalone=transferred/'装载结果.html';shutil.copyfile(offline,standalone);assert len(list(transferred.iterdir()))==1
  network=[];offctx=browser.new_context(offline=True,viewport={'width':1440,'height':900},service_workers='block');offctx.route('http://**/*',lambda r:r.abort());offctx.route('https://**/*',lambda r:r.abort());off=offctx.new_page();off.on('pageerror',lambda e:errors.append(str(e)));off.on('request',lambda r:network.append(r.url) if r.url.startswith(('http://','https://')) else None);off.goto(standalone.resolve().as_uri());canvas=off.get_by_label('交互式三维车厢');expect(canvas).to_be_visible(timeout=30000);expect(off.get_by_label('离线装载顺序')).to_have_value('0');off.get_by_role('button',name='下一件',exact=True).click();expect(canvas).to_have_attribute('data-rendered-count','1');off.get_by_label('离线回放速度').select_option('4');off.get_by_role('button',name='播放',exact=True).click();expect(off.get_by_label('离线装载顺序')).to_have_value(re.compile(r'^(?:[4-9]|1[0-7])$'));off.get_by_role('button',name='暂停',exact=True).click();slider=off.get_by_label('离线装载顺序');slider.focus();slider.press('Home');[slider.press('ArrowRight') for _ in range(8)];expect(canvas).to_have_attribute('data-rendered-count','8');off.get_by_role('button',name='显示全部',exact=True).click();expect(canvas).to_have_attribute('data-rendered-count','17');off.screenshot(path=str(OUT/'09_offline_full.png'))
  data=off.locator('#archive-data').text_content();j=json.loads(data);assert j['vehicle']['vehicle']['inner_m']==[6,3,1] and len(j['vehicle']['placements'])==17;bb=canvas.bounding_box();start=canvas.get_attribute('data-camera');off.mouse.move(bb['x']+bb['width']*.7,bb['y']+bb['height']*.6);off.mouse.down();off.mouse.move(bb['x']+bb['width']*.6,bb['y']+bb['height']*.5,steps=12);off.mouse.up();off.wait_for_timeout(250);assert canvas.get_attribute('data-camera')!=start;off.mouse.wheel(0,-250);off.wait_for_timeout(200);zoom=canvas.get_attribute('data-camera');off.mouse.down(button='right');off.mouse.move(bb['x']+bb['width']*.5,bb['y']+bb['height']*.45,steps=8);off.mouse.up(button='right');off.wait_for_timeout(200);assert canvas.get_attribute('data-camera')!=zoom;off.get_by_role('button',name='重置视角',exact=True).click();off.wait_for_timeout(200)
  point=None
  for y in range(3,8):
   for x in range(3,9):
    xx=bb['x']+bb['width']*x/11;yy=bb['y']+bb['height']*y/10;off.mouse.move(xx,yy);off.wait_for_timeout(25)
    if off.locator('.loading-hover').is_visible():point=(xx,yy);break
   if point:break
  assert point;off.mouse.click(*point);expect(off.locator('aside')).to_contain_text('订单号');off.get_by_role('button',name='俯视',exact=True).click();off.wait_for_timeout(200);off.screenshot(path=str(OUT/'10_offline_selected_top.png'));assert network==[],network;(OUT/'offline_result.json').write_text(json.dumps({'file':standalone.name,'status':'PASS','http_requests':network,'mode':'offline file://, one transferred file, no workbench API access'},ensure_ascii=False,indent=2),encoding='utf8');offctx.close();checks.append('单文件复制到空目录，断网file://打开；旋转/缩放/平移/选中/播放/暂停/拖动正常，HTTP/HTTPS请求0')
  tab('本地数据');page.get_by_role('button',name='装载结果',exact=True).click();expect(page.get_by_test_id('archive-data-count')).to_have_text('17');page.get_by_label('业务筛选字段').select_option('订单号');page.get_by_label('业务数据搜索').fill('000001');page.locator('.archive-business-search').get_by_role('button',name='查询',exact=True).click();expect(page.get_by_test_id('archive-data-count')).to_have_text('10');page.get_by_label('业务数据排序').select_option('装载序号');page.get_by_role('button',name='升序 ↑',exact=True).click();expect(page.locator('.archive-business-table tbody tr').first).to_contain_text('17');page.locator('.archive-business-table tbody tr').first.click();expect(page.locator('.archive-record')).to_contain_text('000001');shot('11_local_business_data');checks.append('本地业务类别、字段查询、排序、完整记录与关联入口，无编辑/删除/SQL')
  for w,h in [(1920,1080),(1440,900)]:page.set_viewport_size({'width':w,'height':h});page.wait_for_timeout(200);assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');assert page.locator('main').bounding_box()['height']<=h-59;shot('12_layout_'+str(w))
  page.get_by_label('当前数据集').select_option('DS-253620cd6609');page.get_by_role('button',name='货物',exact=True).click();expect(page.get_by_test_id('archive-data-count')).to_have_text('9223',timeout=30000);page.get_by_role('button',name='下一页',exact=True).click();expect(page.locator('.archive-data-pagination')).to_contain_text('2 /');page.get_by_role('button',name='车辆',exact=True).click();expect(page.get_by_test_id('archive-data-count')).to_have_text('0');shot('13_enterprise_no_vehicles');tab('报告中心');expect(page.get_by_role('button',name=re.compile('独立交互式三维'))).to_be_disabled();enterprise,_=download(page.get_by_role('button',name='货物 CSV ↓',exact=True),'enterprise_cargo.csv');enterprise_rows=list(csv.DictReader(io.StringIO(enterprise.read_text(encoding='utf-8-sig'))));assert len(enterprise_rows)==9223;assert sum(r['历史运费（元）']=='' for r in enterprise_rows)==8;checks.append('企业9223票只读浏览与分页，8票运费缺失保留，无车辆/三维导出，真实CSV下载')
  open_archive();tab('报告中心');expect(page.locator('.archive-export-history')).not_to_have_count(0);shot('14_report_history');page.reload();expect(page.locator('.archive-report-center')).to_contain_text(RUN,timeout=30000);checks.append('报告中心真实生成清单与页面刷新恢复上下文')
  # Six-page regression with existing saved context. No model requests or state writes.
  for index,name in enumerate(['计划导入','仓储仿真','作业事件','智能分析','单车装载','运行档案']):
   page.locator('.sidebar nav').get_by_role('button',name=re.compile(name)).click()
   if index==0:expect(page.get_by_label('货物单号搜索')).to_be_visible()
   elif index==1:expect(page.get_by_label('交互式三维仓库')).to_be_visible(timeout=30000)
   elif index==2:expect(page.get_by_test_id('events-result-count')).to_be_visible(timeout=30000)
   elif index==3:expect(page.get_by_label('向智能助手提问')).to_be_visible(timeout=30000)
   elif index==4:expect(page.get_by_label('交互式三维车厢')).to_be_visible(timeout=30000)
   else:expect(page.locator('.archive-report-center')).to_be_visible(timeout=30000)
  checks.append('六页真实导航、同一Run上下文及前五页聚焦回归；未调用算法/模型')
  # Explicit list fixture covers statuses absent from current schema without creating fake saved runs.
  fixturectx=browser.new_context(viewport={'width':1440,'height':900});fp=fixturectx.new_page();stopped=copy.deepcopy(catalog);stopped['statuses']=['未开始','已停止','存在异常'];stopped['items']=[{**catalog['items'][0],'id':'FIXTURE-STOPPED','status':'已停止','source_label':'隔离状态测试夹具'},{**catalog['items'][1],'id':'FIXTURE-ISSUE','status':'存在异常','source_label':'隔离状态测试夹具'}];stopped['total']=2
  def fixture_catalog(route):
   data=copy.deepcopy(stopped)
   if 'status=' in route.request.url:
    from urllib.parse import parse_qs,urlparse
    state=parse_qs(urlparse(route.request.url).query).get('status',[''])[0];data['items']=[r for r in data['items'] if r['status']==state];data['total']=len(data['items'])
   route.fulfill(json=data)
  fixturectx.route('**/api/archive/catalog?*',fixture_catalog);fp.goto(f'{BASE}/#page-5?dataset={DATA}&key={RUN}');expect(fp.locator('.archive-run-scroll')).to_contain_text('FIXTURE-STOPPED');expect(fp.locator('.archive-run-scroll')).to_contain_text('FIXTURE-ISSUE');fp.get_by_label('档案状态筛选').select_option('已停止');fp.locator('.archive-filters').get_by_role('button',name='查询',exact=True).click();expect(fp.locator('.archive-run-scroll tbody tr')).to_have_count(1);fp.screenshot(path=str(OUT/'15_explicit_status_fixture.png'));fixturectx.close();checks.append('显式浏览器夹具验证已停止/存在异常记录与筛选，不写正式Run')
  assert hashes()==before,{'before':before,'after':hashes()};assert not errors,errors;assert not any('/api/warehouse/start' in u or '/api/analysis/chat' in u or '/api/import' in u or u.endswith('/api/runs') for u in posts);checks.append('四个数据库文件完整SHA256一致，所有导出与浏览均只读')
  (OUT/'results.json').write_text(json.dumps({'status':'PASS','browser':'headed Google Chrome','run':RUN,'dataset':DATA,'checks':checks,'page_errors':errors,'database_hashes':before,'pdf_pages':len(reader.pages),'offline_http_requests':0},ensure_ascii=False,indent=2),encoding='utf8');print(OUT)
 except Exception as e:
  shot('FAILURE');(OUT/'failure.json').write_text(json.dumps({'status':'FAIL','error':str(e),'checks':checks,'page_errors':errors},ensure_ascii=False,indent=2),encoding='utf8');raise
 finally:browser.close()
