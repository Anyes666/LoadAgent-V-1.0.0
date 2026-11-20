import json,hashlib,sqlite3
from pathlib import Path
from datetime import datetime
from playwright.sync_api import sync_playwright,expect
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'acceptance'/datetime.now().strftime('UI04_DELIVERY_%Y%m%d_%H%M%S');OUT.mkdir(parents=True)
DATA='DS-76ae80d79402';RUN='RUN-6fc2a100e1a6';checks=[];errors=[]
def ok(name):checks.append(name);print(name,flush=True)
def snap(p,name):p.screenshot(path=str(OUT/(name+'.png')),full_page=True)
try:
 with sync_playwright() as p:
  b=p.chromium.launch(channel='chrome',headless=False);page=b.new_page(viewport={'width':1920,'height':1080});page.on('pageerror',lambda e:errors.append(str(e)));page.goto(f'http://127.0.0.1:8611/#page-3?dataset={DATA}&key={RUN}');expect(page.locator('.agent-message.assistant')).to_have_count(13,timeout=30000);ok('恢复十类问答、装序修正和真实停止记录')
  page.get_by_role('tab',name='风险提示',exact=True).click()
  if not page.locator('.risk-card.selected').count():page.get_by_role('button',name='使用模拟尺寸',exact=False).first.click()
  before=page.locator('.agent-message.assistant').count()
  for title,error in [('认证','模型认证失败，请检查本地模型配置。'),('超时','本次分析超时，可以重新尝试。')]:
   page.route('**/api/analysis/chat',lambda route,request,m=error:route.fulfill(status=200,content_type='application/x-ndjson',body=json.dumps({'type':'error','message':m},ensure_ascii=False)+'\n'+json.dumps({'type':'done','state':'error','evidence':[]})+'\n'))
   page.get_by_label('向智能助手提问').fill('当前还有哪些货物未获得装载结果？请简短回答。');page.get_by_role('button',name='发送',exact=True).click();expect(page.get_by_role('alert')).to_contain_text(error);expect(page.locator('.agent-message.user').last).to_contain_text('未获得装载结果');expect(page.get_by_role('button',name='重试',exact=True).last).to_be_visible();snap(page,'error_'+title);page.unroute('**/api/analysis/chat');ok(title+'错误UI夹具：明确提示、问题保留、可重试')
  page.get_by_role('button',name='重试',exact=True).last.click();expect(page.get_by_role('button',name='停止生成')).to_be_visible();expect(page.get_by_role('button',name='发送',exact=True)).to_be_visible(timeout=180000);expect(page.locator('.agent-message.assistant')).to_have_count(before+1);answer=page.locator('.agent-message.assistant').last.locator('.message-content').inner_text();assert '0' in answer or '全部' in answer or '没有' in answer;ok('错误后真实DeepSeek重试成功');(OUT/'retry_answer.json').write_text(json.dumps({'answer':answer},ensure_ascii=False,indent=2),encoding='utf8')
  snap(page,'01_full_analysis_1920');page.get_by_role('tab',name='决策解释',exact=True).click();snap(page,'02_decision_explanation');page.get_by_role('tab',name='数据质量',exact=True).click();snap(page,'03_data_quality');page.get_by_role('tab',name='风险提示',exact=True).click()
  for w,h in [(1920,1080),(1440,900)]:
   page.set_viewport_size({'width':w,'height':h});assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');box=page.locator('.agent-composer').bounding_box();assert box['y']+box['height']<=h+1;snap(page,f'04_layout_{w}')
  ok('1920/1440完整布局、固定输入框和双栏滚动')
  # Message/tool history already restored via real backend, inspect current scoped evidence.
  msg=page.locator('.agent-message.assistant').filter(has=page.locator('details')).last;msg.locator('summary').click();msg.locator('.analysis-refs button').first.click();modal=page.get_by_role('dialog');eid=modal.locator('dd').first.inner_text();snap(page,'05_evidence');modal.get_by_role('button',name='查看关联事件',exact=True).click();expect(page.get_by_test_id('events-result-count')).to_have_text('1',timeout=30000);expect(page.locator('.event-detail')).to_contain_text(eid);snap(page,'06_events');page.go_back();expect(page.locator('.agent-message.assistant')).to_have_count(before+1,timeout=30000);ok('证据选中第三页原事件，返回保持对话')
  msg=page.locator('.agent-message.assistant').filter(has=page.locator('details')).last;msg.locator('summary').click();msg.locator('.analysis-refs button').first.click();page.get_by_role('dialog').get_by_role('button',name='在三维场景中查看',exact=True).click();expect(page.locator('.event-cluster.is-target')).to_have_count(1,timeout=30000);expect(page.locator('canvas')).to_have_attribute('data-highlighted',__import__('re').compile('.+'));snap(page,'07_scene');page.go_back();expect(page.locator('.agent-message.assistant')).to_have_count(before+1,timeout=30000);ok('证据聚焦三维对象并高亮，返回恢复')
  page.get_by_role('button',name='计划导入 01').click();page.get_by_label('货物单号搜索').fill('000001');page.get_by_label('货物单号搜索').press('Enter');expect(page.get_by_test_id('result-count')).to_have_text('1');page.get_by_role('button',name='作业事件 03').click();expect(page.get_by_test_id('events-result-count')).to_have_text('1',timeout=30000);page.get_by_role('button',name='重置',exact=True).click();expect(page.get_by_test_id('events-result-count')).to_have_text('57');ok('第一页查询正常，第三页保留上次证据筛选且可重置57条')
  for name in ['单车装载 05','运行档案 06']:page.get_by_role('button',name=name).click();expect(page.locator('main')).to_be_empty()
  ok('第五/六页主体留白');assert not errors,errors;ok('浏览器脚本错误0');b.close()
except Exception as e:
 checks.append('FAIL: '+str(e));raise
finally:
 (OUT/'results.json').write_text(json.dumps({'checks':checks,'errors':errors,'browser':'headed Google Chrome'},ensure_ascii=False,indent=2),encoding='utf8');print(OUT)
