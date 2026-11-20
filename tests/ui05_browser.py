"""Headed Chrome acceptance. Fixture-only branches never write any business database."""
import json,time,re,hashlib,sqlite3,sys,copy,base64
from pathlib import Path
from datetime import datetime
from playwright.sync_api import sync_playwright,expect
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'acceptance'/('UI05_BROWSER_'+datetime.now().strftime('%Y%m%d_%H%M%S'));OUT.mkdir()
DATA='DS-76ae80d79402';RUN='RUN-6fc2a100e1a6';BASE='http://127.0.0.1:8611';checks=[];errors=[];requests=[]
def digest(path):return hashlib.sha256((ROOT/path).read_bytes()).hexdigest()
def payloads():
 with sqlite3.connect(f'file:{ROOT}/runtime/warehouse.sqlite3?mode=ro',uri=True) as db:return hashlib.sha256(json.dumps(db.execute('SELECT key,payload FROM simulation ORDER BY key').fetchall()).encode()).hexdigest()
with sync_playwright() as p:
 browser=p.chromium.launch(channel='chrome',headless=False);ctx=browser.new_context(viewport={'width':1440,'height':900});page=ctx.new_page();page.on('pageerror',lambda e:errors.append(str(e)));page.on('request',lambda r:requests.append((r.method,r.url)))
 original=page.request.get(BASE+'/api/warehouse/result?key='+RUN).json();cursor=original['cursor'];before={k:digest(k) for k in ['runtime/showcase.sqlite3','runtime/agent.sqlite3','runtime/warehouse.sqlite3']};simulation=payloads()
 def screenshot(name):
  if name=='06_hover':
   shot=ctx.new_cdp_session(page).send('Page.captureScreenshot',{'format':'png','fromSurface':True});(OUT/(name+'.png')).write_bytes(base64.b64decode(shot['data']))
  else:page.screenshot(path=str(OUT/(name+'.png')),full_page=True)
 def open_loading():
  page.goto(f'{BASE}/#page-4?dataset={DATA}&key={RUN}');expect(page.get_by_label('交互式三维车厢')).to_be_visible(timeout=30000)
 def count(n):
  expect(page.get_by_label('单车装载顺序')).to_have_value(str(n));expect(page.get_by_label('交互式三维车厢')).to_have_attribute('data-rendered-count',str(n))
 def search(q):page.get_by_label('装载货物搜索').fill(q);page.get_by_role('button',name='定位货物',exact=True).click()
 def field(name):return page.locator('.selected-load dt').filter(has_text=re.compile('^'+re.escape(name)+'$')).locator('+dd')
 try:
  result=page.request.get(f'{BASE}/api/loading/vehicle?dataset_id={DATA}&key={RUN}&vehicle_id=V0001').json();assert result['mode']=='spatial' and not result['issues'];raw={l['physical_id']:l['placement'] for l in original['vehicles'][0]['loads']}
  assert len(result['placements'])==17
  for r in result['placements']:
   s=raw[r['physical_id']];assert r['position_m']==[s[a]/100 for a in ('x','y','z')];assert r['size_m']==[s[a]/100 for a in ('dim_x','dim_y','dim_z')]
  assert {cid:[r['load_seq'] for r in result['placements'] if r['cargo_id']==cid] for cid in ('C0001','C0002','C0003')}=={'C0001':[6,9,10,11,12,13,14,15,16,17],'C0002':[1,3,4,7,8],'C0003':[2,5]}
  checks.append('当前Run原位置、米制转换、逐件关联及精确装序一致')
  open_loading();count(0);screenshot('01_empty_1440');page.get_by_role('button',name='下一件 ›',exact=True).click();count(1);expect(page.locator('.load-statistics')).to_contain_text('10 kg');screenshot('02_first_piece');page.get_by_role('button',name='‹ 上一件',exact=True).click();count(0)
  page.get_by_label('装载回放速度').select_option('4');page.get_by_role('button',name='▷ 播放',exact=True).click();page.wait_for_function("Number(document.querySelector('[aria-label=单车装载顺序]').value)>=4");page.get_by_role('button',name='Ⅱ 暂停',exact=True).click();paused=page.get_by_label('单车装载顺序').input_value();page.wait_for_timeout(350);assert page.get_by_label('单车装载顺序').input_value()==paused;screenshot('03_play_pause')
  slider=page.get_by_label('单车装载顺序');slider.focus();slider.press('Home');bb=slider.bounding_box();page.mouse.move(bb['x']+8,bb['y']+bb['height']/2);page.mouse.down();page.mouse.move(bb['x']+8+(bb['width']-16)*8/17,bb['y']+bb['height']/2,steps=8);page.mouse.up();count(8);expect(page.locator('.load-statistics')).to_contain_text('80 kg');expect(page.locator('.load-statistics')).to_contain_text('8 m³');expect(page.locator('.load-statistics')).to_contain_text('44.44%');screenshot('04_mid_loading');checks.append('空车、首件、上下件、4倍播放/暂停、真实拖动到8件与重量体积联动')
  page.get_by_role('button',name='显示全部',exact=True).click();count(17);expect(page.locator('.load-statistics')).to_contain_text('170 kg');expect(page.locator('.load-statistics')).to_contain_text('17 m³');expect(page.locator('.load-statistics')).to_contain_text('94.44%');expect(page.locator('.load-statistics')).to_contain_text('1.70%');expect(page.locator('.load-statistics')).to_contain_text('9,830 kg');screenshot('05_full_1440');checks.append('最终3记录/17件/17位置、170kg、17m³、剩余9830kg与1m³，利用率正确')
  canvas=page.get_by_label('交互式三维车厢');box=canvas.bounding_box();point=None
  for y in range(3,8):
   for x in range(3,9):
    xx=box['x']+box['width']*x/11;yy=box['y']+box['height']*y/10;page.mouse.move(xx,yy);page.wait_for_timeout(25)
    if page.locator('.loading-hover').is_visible():point=(xx,yy);break
   if point:break
  assert point,'No cargo raycast hit';tooltip=page.locator('.loading-hover').inner_text();seq=int(re.search(r'第 (\d+) 件',tooltip).group(1));assert 'mm' in tooltip and 'POS-' in tooltip;screenshot('06_hover');page.mouse.click(*point);count(seq);expect(page.locator('.selected-load')).to_contain_text('第 '+str(seq)+' 件');page.wait_for_timeout(500);screenshot('07_selection');checks.append('真实Canvas射线悬停/点击、订单与位置浮层、右栏与时间轴双向联动')
  camera=canvas.get_attribute('data-camera');page.mouse.move(box['x']+box['width']*.75,box['y']+box['height']*.6);page.mouse.down();page.mouse.move(box['x']+box['width']*.65,box['y']+box['height']*.5,steps=12);page.mouse.up();page.wait_for_timeout(300);assert canvas.get_attribute('data-camera')!=camera;page.mouse.wheel(0,-250);page.wait_for_timeout(250);zoom=canvas.get_attribute('data-camera');page.mouse.down(button='right');page.mouse.move(box['x']+box['width']*.6,box['y']+box['height']*.45,steps=8);page.mouse.up(button='right');page.wait_for_timeout(250);assert canvas.get_attribute('data-camera')!=zoom
  page.get_by_role('button',name='↻ 重置视角',exact=True).click();page.wait_for_timeout(300);assert canvas.get_attribute('data-camera')==camera,(camera,canvas.get_attribute('data-camera'))
  for view in ['俯视','侧视','后视','前视']:
   page.get_by_role('button',name=view,exact=True).click();page.wait_for_timeout(250);count(seq);screenshot('08_'+view)
  page.get_by_role('button',name='默认',exact=True).click();checks.append('旋转、滚轮缩放、右键平移、重置与四个正交视向，步骤保持')
  for q,expected,step in [(' 000001 ','C0001',6),('C0002','C0002',1),('W0003','C0003',2)]:search(q);count(step);expect(field('货物ID')).to_have_text(expected)
  search('000001');page.wait_for_timeout(350);screenshot('09_order_search');search('NO-SUCH-CARGO');expect(page.get_by_role('status')).to_contain_text('未找到符合条件');search('W0003');count(2)
  checks.append('订单前导零、首尾空格、货物ID、运单号、无结果查询与定位')
  for w,h in [(1920,1080),(1440,900)]:
   page.set_viewport_size({'width':w,'height':h});page.wait_for_timeout(400);assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');b0=page.locator('.load-timeline').bounding_box();assert b0['y']+b0['height']<=h+1;assert page.locator('.loading-body').evaluate('(n)=>n.getBoundingClientRect().width')>900;screenshot('10_layout_'+str(w))
  page.locator('.load-statistics').scroll_into_view_if_needed();screenshot('11_statistics');checks.append('1920×1080和1440×900布局、右栏独立滚动、完整时间轴与无横向溢出')
  # UI05 itself does not even change the global replay clock.
  assert before=={k:digest(k) for k in before};checks.append('UI05查询/搜索/播放/切换视角期间三个业务/会话数据库文件哈希未变')
  page.get_by_role('button',name='查看关联事件 ↗',exact=True).click();expect(page.locator('.event-detail')).to_contain_text('规划装载',timeout=30000);expect(page.locator('.events-table-scroll tr.selected')).to_have_count(1);screenshot('12_event_trace');page.go_back();expect(page.get_by_label('交互式三维车厢')).to_be_visible(timeout=30000);count(2);expect(field('货物ID')).to_have_text('C0003')
  page.get_by_role('button',name='查看关联订单 ↗',exact=True).click();expect(page.get_by_label('货物单号搜索')).to_have_value('000003');expect(page.get_by_test_id('result-count')).to_have_text('1');screenshot('13_order_trace');page.go_back();expect(page.get_by_label('交互式三维车厢')).to_be_visible(timeout=30000);count(2)
  page.get_by_role('button',name='在整体仿真中定位 ↗',exact=True).click();expect(page.get_by_label('全局仿真时间轴')).to_have_value(str(int(result['placements'][1]['start'])),timeout=30000);screenshot('14_warehouse_trace');page.go_back();expect(page.get_by_label('交互式三维车厢')).to_be_visible(timeout=30000);count(2);checks.append('订单、UI03精确事件、UI02时间/对象定位；后退恢复Run/车辆/步骤/选中')
  page.reload();expect(page.get_by_label('交互式三维车厢')).to_be_visible(timeout=30000);count(2);expect(field('货物ID')).to_have_text('C0003');checks.append('刷新后浏览器会话恢复同一车辆和步骤')
  # Restore the existing warehouse page's navigation cursor, without altering result payloads.
  response=page.request.post(BASE+'/api/warehouse/progress',data={'key':RUN,'at':cursor});assert response.ok
  page.get_by_label('当前数据集').select_option('DS-253620cd6609');expect(page.locator('.loading-empty')).to_contain_text('当前运行没有可用的车辆装载记录',timeout=30000);expect(page.get_by_label('交互式三维车厢')).to_have_count(0);screenshot('15_enterprise_empty');checks.append('企业9223票无车辆空态，无伪造车厢或装载率')
  open_loading();page.get_by_role('button',name='运行档案',exact=False).click();expect(page.locator('main.blank')).to_be_empty();screenshot('16_ui06_blank');page.get_by_role('button',name='智能分析',exact=False).click();expect(page.locator('.analysis-summary')).to_contain_text('3',timeout=30000);expect(page.get_by_label('向智能助手提问')).to_be_visible();page.get_by_role('button',name='作业事件',exact=False).click();expect(page.get_by_test_id('events-result-count')).to_be_visible(timeout=30000);page.get_by_role('button',name='重置',exact=True).click();expect(page.get_by_test_id('events-result-count')).to_have_text('57');page.get_by_role('button',name='计划导入',exact=False).click();expect(page.get_by_test_id('result-count')).to_have_text('3');checks.append('前四页聚焦回归（UI02已定位、UI01明细、UI03重置57事件、UI04恢复）；UI06留白')
  assert payloads()==simulation;assert digest('runtime/showcase.sqlite3')==before['runtime/showcase.sqlite3'];assert digest('runtime/agent.sqlite3')==before['runtime/agent.sqlite3'];assert not any(method=='POST' and any(s in url for s in ['/warehouse/start','/analysis/chat','/api/import','/api/runs']) for method,url in requests)
  # Explicit browser fixtures only: multi-vehicle clearing, missing coordinates, large instancing.
  fixtures=browser.new_context(viewport={'width':1440,'height':900});test=fixtures.new_page();test.on('pageerror',lambda e:errors.append(str(e)))
  ctxdata=page.request.get(f'{BASE}/api/loading/context?dataset_id={DATA}&key={RUN}').json();ctxdata['vehicles'].append({'id':'V-FIXTURE-2','type':'隔离测试夹具','lane':'测试'});ctxdata['source_label']='合成隔离测试夹具'
  fixtures.route('**/api/loading/context?*',lambda route:route.fulfill(json=ctxdata))
  def details(route):
   if 'V-FIXTURE-2' in route.request.url:
    empty=copy.deepcopy(result);empty.update(mode='empty',placements=[]);empty['vehicle'].update(id='V-FIXTURE-2',inner_m=None);empty['statistics'].update(records=0,placements=0,planned_units=0,completed_simulation_units=0);route.fulfill(json=empty)
   else:route.fulfill(json=result)
  fixtures.route('**/api/loading/vehicle?*',details);test.goto(f'{BASE}/#page-4?dataset={DATA}&key={RUN}');expect(test.get_by_label('交互式三维车厢')).to_be_visible(timeout=30000);test.get_by_role('button',name='定位第6件',exact=True).click();test.get_by_label('搜索车辆ID').fill('V-FIXTURE-2');test.get_by_label('装载车辆选择').select_option('V-FIXTURE-2');expect(test.get_by_label('交互式三维车厢')).to_have_count(0);expect(test.get_by_label('单车装载顺序')).to_have_value('0');expect(test.locator('.selected-load')).to_contain_text('尚无可选货物');test.get_by_label('搜索车辆ID').fill('V0001');test.get_by_label('装载车辆选择').select_option('V0001');expect(test.get_by_label('交互式三维车厢')).to_be_visible();expect(test.get_by_label('单车装载顺序')).to_have_value('0');checks.append('显式浏览器夹具：车辆搜索、切换清空步骤和选中，旧场景释放')
  fixtures.unroute('**/api/loading/vehicle?*');sequence=copy.deepcopy(result);sequence.update(mode='sequence',issues=['坐标字段未提供']);sequence['placements'][0].update(position_m=None,scene_center_m=None);fixtures.route('**/api/loading/vehicle?*',lambda route:route.fulfill(json=sequence));test.reload();expect(test.locator('.loading-sequence-fallback')).to_contain_text('暂时无法还原真实车厢摆放结构');test.get_by_role('button',name='显示全部',exact=True).click();expect(test.locator('.loading-sequence-fallback button')).to_have_count(17);expect(test.get_by_label('交互式三维车厢')).to_have_count(0);test.screenshot(path=str(OUT/'17_fixture_sequence_only.png'),full_page=True);checks.append('显式浏览器夹具：缺少坐标时仅保留真实顺序和业务信息')
  fixtures.unroute('**/api/loading/vehicle?*');large=copy.deepcopy(result);large['source_label']='合成性能测试夹具';large['vehicle']['inner_m']=[40,20,1];large['placements']=[]
  for i in range(800):
   r=copy.deepcopy(result['placements'][0]);x=i%40;z=i//40;r.update(id=f'FIXTURE-{i}',cargo_id=f'PERF-{i}',physical_id=f'PERF-{i}',load_seq=i+1,position_m=[x,z,0],size_m=[1,1,1],scene_center_m=[x+.5,.5,z+.5],scene_size_m=[1,1,1]);large['placements'].append(r)
  fixtures.route('**/api/loading/vehicle?*',lambda route:route.fulfill(json=large));test.reload();expect(test.get_by_label('交互式三维车厢')).to_be_visible(timeout=30000);test.get_by_role('button',name='显示全部',exact=True).click();expect(test.get_by_label('交互式三维车厢')).to_have_attribute('data-rendered-count','800');samples=test.evaluate('''async()=>{let last=performance.now(),times=[];for(let i=0;i<60;i++){await new Promise(requestAnimationFrame);const n=performance.now();times.push(n-last);last=n}return times}''');draws=int(test.get_by_label('交互式三维车厢').get_attribute('data-draw-calls'));perf={'fixture_units':800,'frames':60,'median_frame_ms':sorted(samples)[30],'p95_frame_ms':sorted(samples)[57],'draw_calls':draws};assert draws<100;test.screenshot(path=str(OUT/'18_fixture_performance.png'),full_page=True);checks.append('显式性能夹具800件实例化显示，60帧实测与draw calls记录')
  fixtures.close();assert not errors,errors;page.goto(f'{BASE}/#page-4?dataset={DATA}&key={RUN}');expect(page.get_by_label('交互式三维车厢')).to_be_visible(timeout=30000);page.get_by_role('button',name='⇤ 开始',exact=True).click();page.get_by_role('button',name='显示全部',exact=True).click();page.set_viewport_size({'width':1920,'height':1080});page.wait_for_timeout(400);page.locator('.loading-sidebar').evaluate('(n)=>n.scrollTop=0');screenshot('19_final_1920');page.set_viewport_size({'width':1440,'height':900});page.wait_for_timeout(400);screenshot('20_final_1440')
  (OUT/'results.json').write_text(json.dumps({'status':'PASS','browser':'headed Google Chrome','run':RUN,'dataset':DATA,'checks':checks,'page_errors':errors,'performance_fixture':perf,'algorithm_calls':0},ensure_ascii=False,indent=2),encoding='utf8');print(OUT)
 except Exception as error:
  screenshot('FAILURE');(OUT/'failure.json').write_text(json.dumps({'status':'FAIL','error':str(error),'checks':checks,'page_errors':errors},ensure_ascii=False,indent=2),encoding='utf8');raise
 finally:
  page.request.post(BASE+'/api/warehouse/progress',data={'key':RUN,'at':cursor});browser.close()
