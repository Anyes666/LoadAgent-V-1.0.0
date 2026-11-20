"""Final focused browser, isolation and write-guard checks after optimization."""
import json,time,hashlib,subprocess,sys,sqlite3
from pathlib import Path
from datetime import datetime
from playwright.sync_api import sync_playwright,expect
ROOT=Path(__file__).resolve().parents[1];BASE=ROOT/'acceptance/UI02_BROWSER_20261104_233936';OUT=ROOT/'acceptance'/datetime.now().strftime('UI02_FINAL_%Y%m%d_%H%M%S');OUT.mkdir(parents=True)
ids=json.loads((BASE/'identity.json').read_text());results=[]
with sync_playwright() as p:
 b=p.chromium.launch(channel='chrome',headless=False);page=b.new_page(viewport={'width':1920,'height':1080});errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
 page.goto('http://127.0.0.1:8611/#page-1');expect(page.locator('canvas')).to_be_visible()
 page.get_by_label('当前数据集').select_option(ids['dataset']);expect(page.get_by_label('全局仿真时间轴')).to_be_enabled(timeout=30000)
 page.get_by_label('仓储运行选择').select_option(ids['run']);expect(page.locator('.global')).to_contain_text(ids['run'])
 model=page.request.get('http://127.0.0.1:8611/api/warehouse/result?key='+ids['run']).json()
 e=next(e for e in model['events'] if e['kind']=='LOAD');page.get_by_label('当天全部事件').focus();page.get_by_label('当天全部事件').select_option(e['id']);page.get_by_role('button',name='恢复视角',exact=True).click()
 page.get_by_label('定位场景对象').fill('V0001');page.locator('.object-search').get_by_role('button',name='定位').click();expect(page.locator('.warehouse-detail')).to_contain_text('车辆ID');page.get_by_role('button',name='恢复视角',exact=True).click()
 for w,h in [(1920,1080),(1440,900)]:
  page.set_viewport_size({'width':w,'height':h});assert not page.evaluate('!!document.fullscreenElement');expect(page.locator('.sidebar')).to_be_visible();expect(page.locator('.global')).to_be_visible();assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');page.screenshot(path=str(OUT/f'final_full_{w}.png'),full_page=True)
 results.append('正常窗口1920/1440布局、顶部与侧栏完整，未处于全屏')
 # Actual picking after rack geometry batching.
 page.get_by_role('button',name='俯视布局',exact=True).click();page.wait_for_timeout(250);anchors=page.locator('canvas').evaluate('(c)=>c.__anchors');a=next(x for x in anchors if x['key']=='rack:1');page.mouse.click(a['x'],a['y']);expect(page.locator('.warehouse-info-title')).to_contain_text('虚拟货架详情');results.append('货架合并几何后真实拾取正常')
 page.get_by_role('button',name='⛶ 全屏').click();page.wait_for_function('!!document.fullscreenElement');page.evaluate('document.exitFullscreen()');page.wait_for_function('!document.fullscreenElement');results.append('全屏可进入及退出')
 # Two existing runs use independent persisted models.
 runs=page.request.get('http://127.0.0.1:8611/api/runs').json();other=next(r for r in runs if r['id']!=ids['run'])
 body={'dataset_id':other['dataset_id'],'run_id':other['id'],'params':{'unload_seconds':20,'putaway_seconds':40,'pick_seconds':40,'forklifts':2,'storage_mode':'rack'},'compute':False}
 r=page.request.post('http://127.0.0.1:8611/api/warehouse/start',data=body);assert r.ok,r.text();second=r.json();assert second['key']!=model['key'];assert second['business']['status']=='NOT_COMPUTED'
 full=page.request.get('http://127.0.0.1:8611/api/warehouse/result?key='+ids['run']).json();assert full['business']['status']=='COMPUTED' and len(full['business']['placements'])==17;results.append('不同Run结果互不污染')
 # Full enterprise timeline seek after optimization, using normal Chrome launch.
 page.get_by_label('当前数据集').select_option(ids['enterprise']);expect(page.locator('.scene-caption')).to_contain_text('企业历史数据',timeout=30000);expect(page.get_by_label('全局仿真时间轴')).to_be_enabled(timeout=30000);page.get_by_label('按日定位').fill('2025-07-27');page.get_by_label('虚拟分区').select_option('51');expect(page.locator('.global')).to_contain_text('2025-07-27')
 r=page.get_by_label('全局仿真时间轴').bounding_box();start=time.perf_counter();page.mouse.move(r['x']+r['width']*.5,r['y']+r['height']/2);page.mouse.down();page.mouse.move(r['x']+r['width']*.8,r['y']+r['height']/2,steps=12);page.mouse.up();drag=time.perf_counter()-start
 assert drag<2,drag
 results.append(f'9223票普通Chrome真实12步拖动 {drag:.3f}秒')
 page.screenshot(path=str(OUT/'enterprise_27day_final.png'),full_page=True)
 page.get_by_label('当前数据集').select_option(ids['dataset']);expect(page.get_by_label('仓储运行选择')).to_have_value(ids['run'],timeout=30000)
 # Browser checks leave a known saved state for restart verification.
 page.get_by_label('当天全部事件').focus();page.get_by_label('当天全部事件').select_option(e['id']);page.wait_for_timeout(700)
 cursor=float(page.get_by_label('全局仿真时间轴').input_value());assert not errors,errors
 (OUT/'restart_expected.json').write_text(json.dumps({'run':ids['run'],'dataset':ids['dataset'],'cursor':cursor}),encoding='utf8');b.close()
sys.path.insert(0,str(ROOT));from adapter import source_root
guard_dir=OUT/'guard';guard_dir.mkdir();r=subprocess.run([sys.executable,'-B',str(ROOT/'adapter_worker.py'),str(source_root()),'guardcheck',str(guard_dir)],capture_output=True,text=True,encoding='utf8');assert r.returncode==0 and json.loads(r.stdout)['outside_write_blocked'];results.append('Adapter隔离根外写入被审计钩子阻止')
source_hashes=model['business']['source_hashes'];assert all(hashlib.sha256((source_root()/name).read_bytes()).hexdigest()==expected for name,expected in source_hashes.items());results.append('原算法源码哈希与计算时一致')
with sqlite3.connect(ROOT/'runtime/showcase.sqlite3') as db:
 for snapshot,h in db.execute('SELECT payload,sha FROM run_input_snapshot'):assert hashlib.sha256(snapshot.encode()).hexdigest()==h
results.append('全部第一页输入快照哈希校验通过')
(OUT/'results.json').write_text(json.dumps({'status':'PASS','browser':'headed Google Chrome','checks':results,'drag_seconds':drag,'errors':errors},ensure_ascii=False,indent=2),encoding='utf8');print(OUT)
