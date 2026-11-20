"""Real installed Chrome acceptance. Uses the isolated 8612 acceptance database."""
import sys,json,time,traceback,re
from datetime import datetime
sys.stdout.reconfigure(encoding="utf8");sys.stderr.reconfigure(encoding="utf8")
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'acceptance/DISPATCH_ENTRY_20261106_013127'/('browser_'+datetime.now().strftime('%H%M%S'));OUT.mkdir(exist_ok=True)
results=[];errors=[]
def passed(name,**detail):results.append({'name':name,'status':'PASS',**detail});print('PASS',name,flush=True)
with sync_playwright() as p:
 browser=p.chromium.launch(channel='chrome',headless=False)
 ctx=browser.new_context(base_url='http://127.0.0.1:8611',viewport={'width':1920,'height':1080});page=ctx.new_page()
 page.on('pageerror',lambda e:errors.append(str(e)))
 try:
  page.goto('http://127.0.0.1:8611');page.get_by_role('button',name='＋ 新建调度运行').click()
  wizard=page.get_by_role('dialog',name='新建调度运行')
  expect(wizard.locator('.strategy-card')).to_have_count(2);expect(wizard.get_by_role('button',name='继续',exact=True)).to_be_disabled()
  page.screenshot(path=str(OUT/'01_strategy_1920.png'),full_page=True)
  wizard.locator('.strategy-card').filter(has_text='S1 ·').click();expect(wizard.locator('.strategy-card.selected')).to_have_count(1)
  wizard.get_by_role('button',name='继续',exact=True).click();expect(wizard.get_by_text('策略已锁定',exact=True)).to_be_visible()
  draft=page.evaluate("sessionStorage.getItem('showcase.dispatch.draft')")
  page.reload();wizard=page.get_by_role('dialog',name='新建调度运行');expect(wizard.get_by_text('策略已锁定',exact=True)).to_be_visible()
  assert page.evaluate("sessionStorage.getItem('showcase.dispatch.draft')")==draft
  wizard.get_by_role('button',name='查看策略',exact=True).click();expect(wizard.locator('.strategy-card').first).to_be_disabled();wizard.get_by_role('button',name='返回当前草稿').click()
  passed('M1 两卡片、必选、锁定、刷新恢复、返回')
  datasets=page.request.get('/api/datasets').json();dataset=next(d['id'] for d in datasets if d['id']=='DS-76ae80d79402')
  created=[]
  for sid in ['S1','COST_NATIVE']:
   if sid=='COST_NATIVE':
    page.get_by_role('button',name='＋ 新建调度运行').click();wizard=page.get_by_role('dialog',name='新建调度运行');wizard.locator('.strategy-card').filter(has_text='COST ·').click();wizard.get_by_role('button',name='继续',exact=True).click()
   wizard=page.get_by_role('dialog',name='新建调度运行');wizard.get_by_label('运行数据集').select_option(dataset)
   if sid=='S1':
    wizard.get_by_label('运行导入Excel').set_input_files(str(ROOT/'tests/fixtures/dispatch_synthetic_17.xlsx'));wizard.get_by_role('button',name='使用已有数据集',exact=True).click();wizard.get_by_role('checkbox',name='合成计划使用原系统参考计费参数').check()
   else:wizard.get_by_role('button',name='使用合成演示预设').click();expect(wizard.get_by_label('运行配置附录')).to_have_value(re.compile('COST_NATIVE'))
   wizard.get_by_role('button',name='运行前检查',exact=True).click();expect(wizard.get_by_text('运行前检查通过',exact=True)).to_be_visible(timeout=30000)
   page.screenshot(path=str(OUT/('02_'+sid+'_preflight.png')),full_page=True)
   wizard.get_by_role('button',name='冻结并创建运行').click();expect(wizard).not_to_be_visible(timeout=10000)
   panel=page.locator('.dispatch-run-panel');expect(panel).to_contain_text('计算状态：未开始',timeout=10000)
   run=page.request.get('/api/runs').json()[0];assert run['strategy_id']==sid;created.append(run['id'])
   expect(panel.get_by_role('button',name='开始调度仿真')).to_be_disabled()
   panel.get_by_text('授权本Run自动接受原生建议并推进仿真',exact=True).click();panel.get_by_role('button',name='开始调度仿真').click()
   expect(page.locator('.dispatch-run-panel')).to_contain_text('计算状态：完成',timeout=300000)
   final=page.request.get('/api/runs/'+run['id']).json();assert final['actual_strategy']==sid and final['status']=='完成'
   model=page.request.get('/api/warehouse/result?key='+run['id']).json();assert len(model['business']['placements'])==17
   assert len([e for e in model['events'] if e['kind']=='DEPARTURE'])==1
   expect(page.locator('canvas')).to_be_visible(timeout=15000)
   page.screenshot(path=str(OUT/('03_'+sid+'_warehouse_1920.png')),full_page=True)
   before=final['job_id'];again=page.request.post('/api/runs/'+run['id']+'/start',data={'auto_accept':True}).json();assert again['job_id']==before
   page.reload();expect(page.locator('.dispatch-run-panel')).to_contain_text('计算状态：完成',timeout=15000)
   loading=page.request.get('/api/loading/vehicle?dataset_id='+dataset+'&key='+run['id']+'&vehicle_id=V0001').json()
   assert loading['mode']=='spatial',loading['issues']
   archive=page.request.get('/api/archive/detail?dataset_id='+dataset+'&key='+run['id']).json()
   assert archive['status']=='完成'
   (OUT/(sid+'_browser_evidence.json')).write_text(json.dumps({'run':final,'model':model,'loading':loading,'archive':archive},ensure_ascii=False,indent=2),encoding='utf8')
   if sid=='COST_NATIVE':assert model['business']['costs']['actual_payable_cents']==90000 and len(model['business']['decisions'])>=2
   passed(sid+' 真Chrome创建、授权、原生计算、17件空间装载、发车、恢复',run_id=run['id'])
   page.get_by_role('button',name='单车装载 05').click();expect(page.locator('canvas')).to_be_visible(timeout=15000);page.screenshot(path=str(OUT/('04_'+sid+'_loading.png')),full_page=True)
   page.get_by_role('button',name='运行档案 06').click();expect(page.get_by_text('运行档案',exact=True).first).to_be_visible();page.screenshot(path=str(OUT/('05_'+sid+'_archive.png')),full_page=True)
  assert len(set(created))==2
  for width,height in [(1440,900),(1920,1080)]:
   page.set_viewport_size({'width':width,'height':height});page.get_by_role('button',name='＋ 新建调度运行').click();expect(page.get_by_role('dialog')).to_be_visible()
   assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
   page.screenshot(path=str(OUT/f'06_strategy_{width}.png'),full_page=True);page.get_by_role('button',name='关闭新建运行').click()
  passed('两运行隔离、1920与1440布局、无横向溢出')
  page.get_by_role('button',name='＋ 新建调度运行').click();wizard=page.get_by_role('dialog',name='新建调度运行');wizard.locator('.strategy-card').filter(has_text='COST ·').click();wizard.get_by_role('button',name='继续',exact=True).click()
  enterprise=next(d['id'] for d in datasets if d['source_kind']=='ENTERPRISE_HISTORICAL')
  wizard.get_by_label('运行数据集').select_option(enterprise);wizard.get_by_role('button',name='运行前检查',exact=True).click();expect(wizard.get_by_text('运行前检查阻断',exact=True)).to_be_visible()
  expect(wizard.get_by_role('button',name='冻结并创建运行')).to_be_disabled();assert '9223' in wizard.inner_text()
  page.screenshot(path=str(OUT/'07_enterprise_blocked.png'),full_page=True);passed('企业9223条完整保留，超COST范围明确阻断')
  page.get_by_role('button',name='关闭新建运行').click()
  assert not errors,errors
 except Exception as e:
  results.append({'status':'FAIL','error':str(e),'traceback':traceback.format_exc()});page.screenshot(path=str(OUT/'failure_browser.png'),full_page=True);raise
 finally:
  (OUT/'browser_results.json').write_text(json.dumps({'results':results,'page_errors':errors,'browser_version':browser.version},ensure_ascii=False,indent=2),encoding='utf8')
  ctx.close();browser.close()
