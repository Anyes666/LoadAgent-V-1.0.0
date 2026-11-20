"""Real Chrome acceptance for query, source fidelity and event-to-scene navigation."""
import json,time,hashlib,sqlite3,sys
from pathlib import Path
from datetime import datetime,timezone,timedelta
from playwright.sync_api import sync_playwright,expect
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'acceptance'/datetime.now().strftime('UI03_BROWSER_%Y%m%d_%H%M%S');OUT.mkdir(parents=True)
ids=json.loads((ROOT/'acceptance/UI02_BROWSER_20261104_233936/identity.json').read_text());checks=[];errors=[]
def ok(name,detail=None):checks.append({'name':name,'status':'PASS','detail':detail})
def snap(page,name):page.screenshot(path=str(OUT/(name+'.png')),full_page=True)
def count(page,n):expect(page.get_by_test_id('events-result-count')).to_have_text(f'{n:,}',timeout=15000)
def query(page,q,match='exact'):
 page.get_by_label('事件编号搜索').fill(q);page.get_by_label('事件匹配方式').select_option(match);page.locator('.event-filters').get_by_role('button',name='查询',exact=True).click()
def reset(page):page.get_by_role('button',name='重置',exact=True).click();count(page,57)
def select(page,event):
 reset(page);query(page,event['id']);count(page,1);page.locator('.events-table-scroll tbody tr').first.click();expect(page.locator('.event-detail-scroll')).to_contain_text(event['id'])
def source_hashes():
 with sqlite3.connect(ROOT/'runtime/warehouse.sqlite3') as db:models={k:hashlib.sha256(v.encode()).hexdigest() for k,v in db.execute('SELECT key,payload FROM simulation')}
 with sqlite3.connect(ROOT/'runtime/showcase.sqlite3') as db:inputs={k:hashlib.sha256(v.encode()).hexdigest() for k,v in db.execute('SELECT run_id,payload FROM run_input_snapshot')}
 return {'models':models,'inputs':inputs}
before=source_hashes()
try:
 with sync_playwright() as p:
  b=p.chromium.launch(channel='chrome',headless=False);page=b.new_page(viewport={'width':1920,'height':1080});page.on('pageerror',lambda e:errors.append(str(e)))
  url='http://127.0.0.1:8611/#page-2?dataset='+ids['dataset']+'&key='+ids['run'];page.goto(url);count(page,57)
  model=page.request.get('http://127.0.0.1:8611/api/warehouse/result?key='+ids['run']).json();api_base='http://127.0.0.1:8611/api/events?dataset_id='+ids['dataset']+'&key='+ids['run']
  rows=page.request.get(api_base+'&size=100').json()['items'];assert [(e['event_id'],e['at']) for e in rows]==[(e['id'],e['at']) for e in model['events']];ok('57条事件ID、时刻及排序与第二页逐项一致')
  assert len(page.locator('.events-table-scroll tbody tr').all())==20;ok('初始后端20条分页')
  for text,n in [('货物到场',3),('车辆到场',1),('仓储作业',18),('装车及离场',35)]:
   page.locator('.overview-card').filter(has_text=text).click();count(page,n)
  reset(page);snap(page,'01_full_events_1920');snap(page,'02_overview');ok('概览统计来自当前Run且可切换分类')
  for q,field in [('E0000001','event_id'),('000001','order_id'),('C0001','cargo_id'),('W0001','waybill'),('V0001','vehicle_id'),('FL-01','forklift_id')]:
   reset(page);query(page,' '+q+' ');n=sum(r.get(field)==q or r.get('entity_id')==q for r in rows);count(page,n);assert n>0
  ok('事件/订单/货物/运单/车辆/叉车编号搜索、首尾空格和前导零')
  reset(page);query(page,'000','exact');count(page,0);query(page,'000','partial');assert int(page.get_by_test_id('events-result-count').inner_text().replace(',',''))>0;ok('精确与部分匹配')
  reset(page);page.get_by_label('指定日期').fill('2025-07-01');page.get_by_label('事件类型').select_option('vehicle_arrival');page.get_by_label('事件编号搜索').fill('V0001');page.locator('.event-filters').get_by_role('button',name='查询',exact=True).click();count(page,1);snap(page,'10_joint_query');ok('日期、事件类型和车辆ID联合AND筛选')
  reset(page);page.get_by_label('事件来源').select_option('PLANNED_LOADING_REPLAY');page.locator('.event-filters').get_by_role('button',name='查询',exact=True).click();count(page,34);ok('来源筛选区分规划装载回放')
  reset(page);page.get_by_label('事件开始时间').fill('2025-07-01T08:00');page.get_by_label('事件结束时间').fill('2025-07-01T08:00:51');page.locator('.event-filters').get_by_role('button',name='查询',exact=True).click();count(page,35);ok('秒级时间段查询')
  reset(page);page.get_by_label('事件状态').select_option('pending');page.locator('.event-filters').get_by_role('button',name='查询',exact=True).click();cursor=page.request.get(api_base).json()['cursor'];count(page,sum(r['at']>cursor for r in rows));ok('状态按当前Run游标动态筛选')
  reset(page);page.get_by_label('事件类型').select_option('exception');page.locator('.event-filters').get_by_role('button',name='查询',exact=True).click();count(page,0);expect(page.get_by_text('当前运行未发现已记录异常。',exact=True)).to_be_visible();snap(page,'08_no_recorded_exception');ok('无已记录异常时真实空状态')
  reset(page);page.get_by_label('事件时间排序').select_option('desc');expect(page.locator('.events-table-scroll tbody tr').first).to_contain_text('08:01:01');page.get_by_label('事件时间排序').select_option('asc');expect(page.locator('.events-table-scroll tbody tr').first).to_contain_text('07:01:00');ok('正倒序稳定')
  page.get_by_label('事件每页条数').select_option('50');expect(page.locator('.events-table-scroll tbody tr')).to_have_count(50);page.get_by_role('button',name='事件下一页').click();expect(page.locator('.events-table-scroll tbody tr')).to_have_count(7);page.get_by_label('事件每页条数').select_option('100');expect(page.locator('.events-table-scroll tbody tr')).to_have_count(57);ok('20/50/100分页正确')
  for kind,name in [('CARGO_ARRIVAL','03_cargo_arrival'),('VEHICLE_ARRIVAL','04_vehicle_arrival'),('PUTAWAY','05_virtual_warehouse'),('LOAD','06_loading'),('DEPARTURE','07_departure')]:
   e=next(e for e in model['events'] if e['kind']==kind);select(page,e);snap(page,name)
   expect(page.locator('.event-detail-scroll')).to_contain_text('事件生成时间');expect(page.locator('.event-detail-scroll')).to_contain_text('未记录')
   if kind=='LOAD':expect(page.locator('.event-detail-scroll')).to_contain_text('Placement引用')
  ok('五类详情、来源、任务与Placement引用；生成时间缺项如实显示')
  # Actual navigation, exact time, object outline and timeline target.
  for kind,object_key,panel in [('CARGO_ARRIVAL','cargo:C0001','货物作业详情'),('PUTAWAY','forklift:FL-01','叉车作业详情'),('STORED','rack:0','虚拟货架详情'),('VEHICLE_ARRIVAL','vehicle:V0001','车辆作业详情'),('LOAD','cargo:C0002','货物作业详情'),('DEPARTURE','vehicle:V0001','车辆作业详情')]:
   e=next(e for e in model['events'] if e['kind']==kind);select(page,e);old_query=page.get_by_label('事件编号搜索').input_value();page.get_by_role('button',name='在三维场景中定位',exact=True).click();expected_time=datetime.fromtimestamp(e['at'],timezone(timedelta(hours=8))).strftime('%Y-%m-%d %H:%M:%S');expect(page.get_by_test_id('warehouse-clock')).to_have_text(expected_time,timeout=30000);expect(page.locator('.warehouse-info-title')).to_contain_text(panel);expect(page.locator('canvas')).to_have_attribute('data-highlighted',object_key,timeout=10000);expect(page.locator('.event-cluster.is-target')).to_have_count(1);expect(page.locator('.global')).to_contain_text(ids['run']);snap(page,'11_link_'+kind.lower());page.go_back();count(page,1);expect(page.get_by_label('事件编号搜索')).to_have_value(old_query);expect(page.locator('.event-detail-scroll')).to_contain_text(e['id'])
   if kind=='DEPARTURE':expect(page.locator('.detail-event-name')).to_contain_text('已回放')
  ok('货物/叉车/货架/车辆/装车/离场真实跨页定位、对象轮廓与时间轴高亮')
  page.go_forward();expect(page.get_by_test_id('warehouse-clock')).to_have_text(expected_time,timeout=30000);page.go_back();count(page,1);ok('浏览器前进后退保持事件身份与筛选')
  reset(page);page.get_by_label('事件每页条数').select_option('20');expect(page.locator('.events-table-scroll tbody tr')).to_have_count(20);page.get_by_role('button',name='事件下一页').click();expect(page.get_by_test_id('events-page-number')).to_have_text('2 / 3');page.locator('.events-table-scroll tbody tr').nth(10).click();scroll_before=page.locator('.events-table-scroll').evaluate('e=>e.scrollTop');selected_text=page.locator('.event-detail-scroll').inner_text();page.get_by_role('button',name='在三维场景中定位',exact=True).click();expect(page.get_by_test_id('warehouse-clock')).to_be_visible();page.go_back();expect(page.get_by_test_id('events-page-number')).to_have_text('2 / 3',timeout=30000);expect(page.locator('.event-detail-scroll')).to_contain_text('Placement引用');page.wait_for_timeout(200);scroll_after=page.locator('.events-table-scroll').evaluate('e=>e.scrollTop');assert abs(scroll_after-scroll_before)<3,(scroll_before,scroll_after);ok('返回恢复分页、选中事件和列表滚动位置',{'scroll_before':scroll_before,'scroll_after':scroll_after})
  reset(page)
  for w,h in [(1920,1080),(1440,900)]:
   page.set_viewport_size({'width':w,'height':h});assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');assert page.locator('.events-table-scroll').evaluate('e=>e.scrollWidth<=e.clientWidth');snap(page,f'15_layout_{w}')
  ok('1920/1440页面及表格无横向滚动')
  # Enterprise preview remains on the same existing source.
  page.get_by_label('当前数据集').select_option(ids['enterprise']);count(page,46115);page.get_by_label('事件类型').select_option('cargo_arrival');page.locator('.event-filters').get_by_role('button',name='查询',exact=True).click();count(page,9223);ok('企业9223票到场事件全部可查')
  page.get_by_label('事件专线').select_option('沈阳');page.get_by_label('事件开始时间').fill('2025-07-01T00:00');page.get_by_label('事件结束时间').fill('2025-07-27T23:59:59');page.locator('.event-filters').get_by_role('button',name='查询',exact=True).click();assert int(page.get_by_test_id('events-result-count').inner_text().replace(',',''))>0;snap(page,'14_enterprise_27day_query');expect(page.locator('.events-table-scroll tbody tr')).to_have_count(20);ok('企业27天范围、专线联合查询与后端分页')
  ectx=page.request.get('http://127.0.0.1:8611/api/events/context?dataset_id='+ids['enterprise']+'&key=PREVIEW-'+ids['enterprise']).json();assert len(ectx['lanes'])==4
  for category in ['vehicle_arrival','loading','departure']:
   page.get_by_label('事件专线').select_option('');page.get_by_label('事件类型').select_option(category);page.locator('.event-filters').get_by_role('button',name='查询',exact=True).click();count(page,0)
  ok('企业数据无车辆、装车或离场虚构事件')
  page.get_by_role('button',name='重置',exact=True).click();count(page,46115);page.get_by_label('事件每页条数').select_option('100');expect(page.locator('.events-table-scroll tbody tr')).to_have_count(100);page.get_by_role('button',name='事件下一页').click();expect(page.get_by_test_id('events-page-number')).to_have_text('2 / 462');ok('企业大规模分页仅渲染请求页')
  page.get_by_role('button',name='重置',exact=True).click();query(page,'SIM27D-C000001');assert int(page.get_by_test_id('events-result-count').inner_text().replace(',',''))>0;page.locator('.events-table-scroll tbody tr').first.click();expect(page.locator('.event-detail-scroll')).to_contain_text('原始入库时间');ok('企业来源血缘与原始行号可追溯')
  # Invalid cross-dataset request must fail, not leak another run.
  bad=page.request.get('http://127.0.0.1:8611/api/events?dataset_id='+ids['enterprise']+'&key='+ids['run']);assert bad.status==400;ok('跨Dataset与Run组合被拒绝')
  page.get_by_label('当前数据集').select_option(ids['dataset']);count(page,57);ok('切回Run无上一Dataset事件残留')
  page.get_by_role('button',name='计划导入 01').click();expect(page.get_by_test_id('result-count')).to_have_text('3');page.get_by_label('货物单号搜索').fill('000001');page.get_by_label('货物单号搜索').press('Enter');expect(page.get_by_test_id('result-count')).to_have_text('1');ok('第一页原查询功能正常')
  for name in ['智能分析 04','单车装载 05','运行档案 06']:page.get_by_role('button',name=name).click();expect(page.locator('main')).to_be_empty()
  ok('第四至第六页继续留白');assert not errors,errors;ok('Chrome页面脚本错误0');b.close()
 after=source_hashes();assert before==after;ok('全部原输入快照及回放模型payload哈希保持一致')
 with sqlite3.connect(ROOT/'runtime/showcase.sqlite3') as db:
  p=json.loads(db.execute('SELECT payload FROM dataset WHERE id=?',(ids['enterprise'],)).fetchone()[0]);assert sum(c['historical_freight_yuan'] is None for c in p['cargo'])==8
 ok('企业8票历史运费缺失继续保留null')
except Exception as e:
 checks.append({'name':'browser acceptance','status':'FAIL','detail':str(e)});raise
finally:
 (OUT/'results.json').write_text(json.dumps({'browser':'Google Chrome headed','checks':checks,'errors':errors},ensure_ascii=False,indent=2),encoding='utf8');print(OUT)
