"""Continue completed real ten-question acceptance; verify final fixes and enterprise."""
import json,sqlite3,hashlib,time
from pathlib import Path
from datetime import datetime
from playwright.sync_api import sync_playwright,expect
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'acceptance'/datetime.now().strftime('UI04_FINAL_%Y%m%d_%H%M%S');OUT.mkdir(parents=True)
DATA='DS-76ae80d79402';RUN='RUN-6fc2a100e1a6';ENT='DS-253620cd6609';checks=[];errors=[]
def ok(name):checks.append(name);print(name,flush=True)
def snap(p,name):p.screenshot(path=str(OUT/(name+'.png')),full_page=True)
def ask(p,q):
 before=p.locator('.agent-message.assistant').count();p.get_by_label('向智能助手提问').fill(q);p.get_by_role('button',name='发送',exact=True).click();expect(p.get_by_role('button',name='停止生成')).to_be_visible();expect(p.get_by_role('button',name='发送',exact=True)).to_be_visible(timeout=180000);expect(p.locator('.agent-message.assistant')).to_have_count(before+1);msg=p.locator('.agent-message.assistant').last;assert not msg.locator('.agent-error').count();return msg.locator('.message-content').inner_text()
with sync_playwright() as p:
 b=p.chromium.launch(channel='chrome',headless=False);page=b.new_page(viewport={'width':1920,'height':1080});page.on('pageerror',lambda e:errors.append(str(e)));page.goto(f'http://127.0.0.1:8611/#page-3?dataset={DATA}&key={RUN}');expect(page.locator('.agent-message.assistant')).to_have_count(10,timeout=30000);expect(page.locator('.agent-state')).to_have_text('已连接',timeout=45000);ok('十轮真实历史会话恢复')
 page.get_by_role('tab',name='风险提示',exact=True).click()
 if not page.locator('.risk-card.selected').count():page.get_by_role('button',name='使用模拟尺寸',exact=False).first.click()
 page.reload();expect(page.locator('.risk-card.selected')).to_contain_text('使用模拟尺寸',timeout=30000);expect(page.locator('.agent-message.assistant')).to_have_count(10);ok('分析标签、选中风险和对话刷新恢复')
 answer=ask(page,'请只列出货物C0001的精确装载序号集合，不要把不连续集合写成区间，并引用依据。');assert all(str(n) in answer for n in [6,9,10,11,12,13,14,15,16,17]);assert '6–17 连续' not in answer;(OUT/'exact_sequence_answer.json').write_text(json.dumps({'question':'C0001精确装载序号集合','answer':answer},ensure_ascii=False,indent=2),encoding='utf8');snap(page,'01_exact_sequence');ok('真实模型重验不连续装序精确集合')
 for w,h in [(1920,1080),(1440,900)]:
  page.set_viewport_size({'width':w,'height':h});assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');r=page.locator('.agent-composer').bounding_box();assert r['y']+r['height']<=h+1;snap(page,f'02_final_layout_{w}')
 ok('1920/1440布局、独立滚动与固定输入框')
 page.get_by_label('当前数据集').select_option(ENT);expect(page.locator('.analysis-summary')).to_contain_text('9,223',timeout=30000);page.get_by_role('tab',name='数据质量',exact=True).click();expect(page.locator('.agent-message.assistant')).to_have_count(0);snap(page,'03_enterprise_quality');d=page.request.get(f'http://127.0.0.1:8611/api/analysis/dashboard?dataset_id={ENT}&key=PREVIEW-{ENT}').json();assert d['summary']['placements'] is None and d['summary']['vehicles'] is None and d['summary']['missing_historical_freight']==8 and len(d['lanes'])==4 and len(d['days'])==27
 answer=ask(page,'请分析企业27天四条专线的到场情况。目前能否判断车辆装载成功率和利润？请说明输入缺项。');assert any(x in answer for x in ['缺少','未提供','没有','不足']);snap(page,'04_enterprise_real_answer');(OUT/'enterprise_answer.json').write_text(json.dumps({'answer':answer},ensure_ascii=False,indent=2),encoding='utf8');ok('企业真实问答，缺少车辆和Placement时不编造装载成功率与利润')
 page.get_by_label('当前数据集').select_option(DATA);expect(page.locator('.agent-message.assistant')).to_have_count(11,timeout=30000);ok('切换Dataset会话隔离，切回恢复')
 # Retry/fault fixtures are separately identified, never counted as real model answers.
 for label,message in [('认证','模型认证失败，请检查本地模型配置。'),('超时','本次分析超时，可以重新尝试。')]:
  page.route('**/api/analysis/chat',lambda route,request,m=message:route.fulfill(status=200,content_type='application/x-ndjson',body=json.dumps({'type':'error','message':m},ensure_ascii=False)+'\n'+json.dumps({'type':'done','state':'error','evidence':[]})+'\n'))
  page.get_by_label('向智能助手提问').fill('错误界面验证');page.get_by_role('button',name='发送',exact=True).click();expect(page.get_by_role('alert')).to_contain_text(message);expect(page.locator('.agent-message.user').last).to_contain_text('错误界面验证');expect(page.get_by_role('button',name='重试',exact=True).last).to_be_visible();page.unroute('**/api/analysis/chat');ok(label+'错误提示、问题保留与重试按钮（显式传输夹具）')
 page.reload();expect(page.locator('.agent-message.assistant')).to_have_count(11,timeout=30000);page.get_by_label('向智能助手提问').fill('请详细分析当前风险和所有装载顺序');page.get_by_role('button',name='发送',exact=True).click();expect(page.get_by_role('button',name='停止生成')).to_be_visible();page.get_by_role('button',name='停止生成').click();expect(page.get_by_role('button',name='发送',exact=True)).to_be_visible(timeout=90000);expect(page.locator('.agent-message.assistant').last).to_contain_text('已停止生成');ok('真实请求立即停止生成')
 # Verify model-issued evidence after final tool-loop changes.
 msg=page.locator('.agent-message.assistant').filter(has=page.locator('details')).last;msg.locator('summary').click();msg.locator('.analysis-refs button').first.click();modal=page.get_by_role('dialog');eid=modal.locator('dd').first.inner_text();snap(page,'05_evidence');modal.get_by_role('button',name='查看关联事件',exact=True).click();expect(page.get_by_test_id('events-result-count')).to_have_text('1',timeout=30000);expect(page.locator('.event-detail')).to_contain_text(eid);snap(page,'06_link_events');page.go_back();expect(page.locator('.agent-message.assistant')).to_have_count(12,timeout=30000);ok('后端证据跳第三页筛选并自动选中；后退恢复')
 msg=page.locator('.agent-message.assistant').filter(has=page.locator('details')).last;msg.locator('summary').click();msg.locator('.analysis-refs button').first.click();page.get_by_role('dialog').get_by_role('button',name='在三维场景中查看',exact=True).click();expect(page.locator('.event-cluster.is-target')).to_have_count(1,timeout=30000);expect(page.locator('canvas')).to_have_attribute('data-highlighted',__import__('re').compile('.+'));snap(page,'07_link_scene');page.go_back();expect(page.locator('.agent-message.assistant')).to_have_count(12,timeout=30000);ok('证据跳第二页原Run/时间/对象高亮并返回')
 page.get_by_role('button',name='计划导入 01').click();page.get_by_label('货物单号搜索').fill('000001');page.get_by_label('货物单号搜索').press('Enter');expect(page.get_by_test_id('result-count')).to_have_text('1');page.get_by_role('button',name='作业事件 03').click();expect(page.get_by_test_id('events-result-count')).to_have_text('57',timeout=30000);ok('第一页查询和第三页57条事件回归通过')
 for name in ['单车装载 05','运行档案 06']:page.get_by_role('button',name=name).click();expect(page.locator('main')).to_be_empty()
 ok('第五/六页留白');assert not errors,errors;ok('浏览器脚本错误0');b.close()
(OUT/'results.json').write_text(json.dumps({'status':'PASS','browser':'headed Google Chrome','checks':checks,'errors':errors},ensure_ascii=False,indent=2),encoding='utf8');print(OUT)
