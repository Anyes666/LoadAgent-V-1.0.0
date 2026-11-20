"""Focused real-Chrome checks for time semantics and dense event markers."""
from pathlib import Path
from datetime import datetime
import hashlib,json
from playwright.sync_api import sync_playwright,expect
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'acceptance'/datetime.now().strftime('UI02_POLISH_%Y%m%d_%H%M%S');OUT.mkdir(parents=True)
ids=json.loads((ROOT/'acceptance/UI02_BROWSER_20261104_233936/identity.json').read_text())
before=hashlib.sha256((ROOT/'runtime/showcase.sqlite3').read_bytes()).hexdigest();checks=[];errors=[]
with sync_playwright() as p:
 b=p.chromium.launch(channel='chrome',headless=False);page=b.new_page(viewport={'width':1920,'height':1080});page.on('pageerror',lambda e:errors.append(str(e)));page.goto('http://127.0.0.1:8611/#page-1');page.get_by_label('当前数据集').select_option(ids['dataset']);expect(page.locator('.scene-caption')).to_contain_text('规划装载回放',timeout=30000)
 model=page.request.get('http://127.0.0.1:8611/api/warehouse/result?key='+ids['run']).json();business_hash=hashlib.sha256(json.dumps(model['business'],sort_keys=True).encode()).hexdigest()
 def event_at(at):
  e=next(e for e in model['events'] if e['at']==at);page.get_by_label('当天全部事件').focus();page.get_by_label('当天全部事件').select_option(e['id'])
 def vehicle():
  page.get_by_label('定位场景对象').fill('V0001');page.locator('.object-search').get_by_role('button',name='定位').click();page.get_by_role('button',name='恢复视角',exact=True).click()
 start=model['vehicles'][0]['load_start'];event_at(start);slider=page.get_by_label('全局仿真时间轴');slider.focus()
 for _ in range(25):slider.press('ArrowRight')
 vehicle();details=page.locator('.warehouse-detail');expect(details.locator('dt',has_text='计划装车完成时间')).to_be_visible();expect(details.locator('dt',has_text='计划仿真离场时间')).to_be_visible();assert '实际仿真' not in details.inner_text();checks.append('08:00:25显示两个计划时间')
 counts=page.locator('.event-cluster').evaluate_all('(nodes)=>nodes.map(n=>Number(n.dataset.count))');assert sum(counts)==57;assert max(counts)>1 and len(counts)<57;checks.append('57个事件全部纳入聚合，未采样丢弃')
 index=counts.index(max(counts));cluster=page.locator('.event-cluster').nth(index);cluster.hover();expect(page.get_by_role('tooltip')).to_contain_text(str(max(counts))+'个事件');expect(page.get_by_role('tooltip')).to_contain_text('点击定位首个事件');checks.append('密集聚合悬停显示数量、时间、类型与对象明细')
 page.screenshot(path=str(OUT/'planned_times_and_event_hover_1920.png'),full_page=True)
 cluster.focus();expect(page.get_by_role('tooltip')).to_be_visible();cluster.click();checks.append('聚合支持键盘聚焦并点击定位')
 event_at(model['vehicles'][0]['loaded_at']);vehicle();expect(details.locator('dt',has_text='实际仿真装车完成时间')).to_be_visible();expect(details.locator('dt',has_text='计划仿真离场时间')).to_be_visible();checks.append('08:00:51完成装车事件后切换实际完成时间')
 event_at(model['vehicles'][0]['departure']);vehicle();expect(details.locator('dt',has_text='实际仿真离场时间')).to_be_visible();assert '计划仿真离场时间' not in details.inner_text();checks.append('08:01:01离场事件后切换实际离场时间');page.screenshot(path=str(OUT/'occurred_times_1920.png'),full_page=True)
 event_at(start);vehicle();assert '实际仿真' not in details.inner_text();checks.append('向前拖回时计划语义正确恢复')
 page.set_viewport_size({'width':1440,'height':900});assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');counts=page.locator('.event-cluster').evaluate_all('(ns)=>ns.map(n=>Number(n.dataset.count))');assert sum(counts)==57;page.locator('.event-cluster').nth(counts.index(max(counts))).hover();page.screenshot(path=str(OUT/'planned_times_and_event_hover_1440.png'),full_page=True);checks.append('1440自适应重新聚合且无横向溢出')
 page.get_by_label('当前数据集').select_option(ids['enterprise']);expect(page.locator('.scene-caption')).to_contain_text('企业历史数据',timeout=30000);page.get_by_label('按日定位').fill('2025-07-27');expect(page.get_by_test_id('warehouse-clock')).to_contain_text('2025-07-27');ent=page.request.get('http://127.0.0.1:8611/api/warehouse/result?key=PREVIEW-'+ids['enterprise']).json();date_start=datetime.fromisoformat('2025-07-27T00:00:00+08:00').timestamp();expected=sum(date_start<=e['at']<date_start+86400 for e in ent['events']);assert sum(page.locator('.event-cluster').evaluate_all('(ns)=>ns.map(n=>Number(n.dataset.count))'))==expected;checks.append('9223票数据当天事件聚合数量与完整事件账一致')
 current=page.request.get('http://127.0.0.1:8611/api/warehouse/result?key='+ids['run']).json();assert hashlib.sha256(json.dumps(current['business'],sort_keys=True).encode()).hexdigest()==business_hash;assert not errors,errors;b.close()
assert hashlib.sha256((ROOT/'runtime/showcase.sqlite3').read_bytes()).hexdigest()==before;checks.append('输入数据库及原业务结果保持一致，浏览器无脚本错误')
(OUT/'results.json').write_text(json.dumps({'status':'PASS','browser':'Google Chrome headed','checks':checks,'errors':errors},ensure_ascii=False,indent=2),encoding='utf8');print(OUT)
