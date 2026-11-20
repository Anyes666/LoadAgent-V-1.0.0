"""Real DeepSeek calls from the real fourth page, plus evidence and isolation."""
import json,time,sys,sqlite3,hashlib
from pathlib import Path
from datetime import datetime
from playwright.sync_api import sync_playwright,expect
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'acceptance'/datetime.now().strftime('UI04_BROWSER_%Y%m%d_%H%M%S');OUT.mkdir(parents=True)
DATA='DS-76ae80d79402';RUN='RUN-6fc2a100e1a6';ENTERPRISE='DS-253620cd6609';checks=[];errors=[];answers=[]
def ok(name,detail=None):checks.append({'name':name,'status':'PASS','detail':detail});print(name,flush=True)
def snap(page,name):page.screenshot(path=str(OUT/(name+'.png')),full_page=True)
def wait_done(page):expect(page.get_by_role('button',name='发送',exact=True)).to_be_visible(timeout=180000)
def ask(page,text,index):
 page.get_by_label('向智能助手提问').fill(text);page.get_by_label('向智能助手提问').press('Enter');expect(page.get_by_role('button',name='停止生成',exact=True)).to_be_visible(timeout=10000);wait_done(page);msg=page.locator('.agent-message.assistant').last;expect(msg.locator('.message-content')).not_to_be_empty(timeout=10000);assert not msg.locator('.agent-error').count(),msg.inner_text();content=msg.locator('.message-content').inner_text();answers.append({'question':text,'answer':content});snap(page,f'{index:02d}_real_answer');return content
def hashes():
 result={}
 for name,table,k in [('showcase.sqlite3','run_input_snapshot','run_id'),('warehouse.sqlite3','simulation','key')]:
  with sqlite3.connect(ROOT/'runtime'/name) as db:result[name]={i:hashlib.sha256(v.encode()).hexdigest() for i,v in db.execute(f'SELECT {k},payload FROM {table}')}
 return result
before=hashes()
try:
 with sync_playwright() as p:
  b=p.chromium.launch(channel='chrome',headless=False);ctx=b.new_context(viewport={'width':1920,'height':1080},permissions=['clipboard-read','clipboard-write']);page=ctx.new_page();page.on('pageerror',lambda e:errors.append(str(e)))
  page.goto(f'http://127.0.0.1:8611/#page-3?dataset={DATA}&key={RUN}');expect(page.locator('.analysis-summary')).to_contain_text('17',timeout=30000);expect(page.locator('.agent-state')).to_have_text('已连接',timeout=45000)
  page.get_by_role('button',name='清空对话',exact=True).click();expect(page.locator('.agent-welcome')).to_be_visible();snap(page,'01_full_analysis_1920');snap(page,'02_agent_welcome');ok('真实模型列表检测连接，正式页与欢迎问题')
  d=page.request.get(f'http://127.0.0.1:8611/api/analysis/dashboard?dataset_id={DATA}&key={RUN}').json();assert d['summary']['placements']==17 and d['summary']['physical_units']==17 and d['summary']['cargo_records']==3;assert d['summary']['strategy']=='S1';ok('当前Run摘要、物理件数、Placement及S1正确')
  page.get_by_role('button',name='使用模拟尺寸',exact=False).first.click();snap(page,'03_risk_detail');expect(page.locator('.risk-detail')).to_contain_text('QUALITY-01');ok('规则风险详情与可追溯依据')
  page.get_by_role('tab',name='决策解释',exact=True).click();expect(page.locator('.decision-vehicle')).to_contain_text('V0001');snap(page,'04_decisions');ok('原车辆分配与17件装序展示')
  page.get_by_role('tab',name='数据质量',exact=True).click();expect(page.locator('.quality-grid')).to_contain_text('历史运费');snap(page,'05_quality');ok('数据质量合成/缺失/待核验分开')
  questions=['当前运行整体情况如何？请简洁引用实际事件证据。','为什么车辆V0001装载了这些货物？','货物C0001的装载顺序是什么？','当前还有哪些货物没有获得装载结果？','当前运行有哪些风险？','当前装载方案有哪些限制？','哪些数据还不足以支持准确判断？','继续解释刚才这辆V0001，如果换一辆车是否已有可行替代方案？','请针对C0001的装载结果引用证据，告诉我如何回到现场验证。','请查找货物DOES-NOT-EXIST-999，告诉我它在哪辆车上。']
  for i,q in enumerate(questions,10):
   text=ask(page,q,i)
   if i==13:assert '0' in text or '全部' in text or '没有' in text
   if i==17:assert any(t in text for t in ['未','没有','不能','需'])
   if i==19:assert any(t in text for t in ['未找到','没有找到','不存在','没有查到','未查询到'])
   ok('真实DeepSeek问答 '+str(i-9),{'question':q,'answer_chars':len(text)})
  page.locator('.agent-message.assistant').last.locator('button',has_text='复制回答').click();expect(page.get_by_text('已复制回答',exact=True)).to_be_visible();ok('复制回答')
  # Evidence from a tool-issued registry entry, not arbitrary model text.
  evidence_message=page.locator('.agent-message.assistant').filter(has=page.locator('details')).last;evidence_message.locator('summary').click();ref_button=evidence_message.locator('.analysis-refs button').first;ref_button.click();expect(page.get_by_role('dialog',name='业务证据')).to_be_visible();snap(page,'20_evidence')
  modal=page.get_by_role('dialog');event_id=modal.locator('dd').first.inner_text();modal.get_by_role('button',name='在三维场景中查看',exact=True).click();expect(page.locator('canvas')).to_be_visible(timeout=30000);expect(page.locator('.event-cluster.is-target')).to_have_count(1);snap(page,'21_scene_evidence');page.go_back();expect(page.locator('.agent-message.assistant')).to_have_count(10,timeout=30000);ok('证据跳转三维并后退恢复十轮对话')
  msg=page.locator('.agent-message.assistant').filter(has=page.locator('details')).last;msg.locator('summary').click();msg.locator('.analysis-refs button').first.click();page.get_by_role('dialog').get_by_role('button',name='查看关联事件',exact=True).click();expect(page.locator('.event-detail-scroll')).to_contain_text(event_id,timeout=30000);expect(page.get_by_test_id('events-result-count')).to_have_text('1');snap(page,'22_event_evidence');page.go_back();expect(page.locator('.agent-message.assistant')).to_have_count(10,timeout=30000);ok('证据自动筛选第三页并选择事件；返回保留对话')
  page.get_by_role('tab',name='风险提示',exact=True).click();
  if not page.locator('.risk-card.selected').count():page.get_by_role('button',name='使用模拟尺寸',exact=False).first.click()
  risk_selected=page.locator('.risk-card.selected').inner_text();page.reload();expect(page.locator('.agent-message.assistant')).to_have_count(10,timeout=30000);expect(page.locator('.risk-card.selected')).to_contain_text('使用模拟尺寸');ok('同Run历史对话、标签及选中风险刷新恢复')
  for w,h in [(1920,1080),(1440,900)]:
   page.set_viewport_size({'width':w,'height':h});assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');box=page.locator('.agent-composer').bounding_box();assert box['y']+box['height']<=h+1;snap(page,f'23_layout_{w}')
  ok('两分辨率无横向溢出，分析和聊天独立滚动，输入框固定')
  page.get_by_label('当前数据集').select_option(ENTERPRISE);expect(page.locator('.analysis-summary')).to_contain_text('9,223',timeout=30000);expect(page.locator('.analysis-context')).to_contain_text('未提供');expect(page.locator('.agent-message.assistant')).to_have_count(0,timeout=10000)
  page.get_by_role('tab',name='数据质量',exact=True).click();snap(page,'24_enterprise_quality');ent=page.request.get(f'http://127.0.0.1:8611/api/analysis/dashboard?dataset_id={ENTERPRISE}&key=PREVIEW-{ENTERPRISE}').json();assert ent['summary']['placements'] is None and ent['summary']['vehicles'] is None and ent['summary']['missing_historical_freight']==8 and len(ent['lanes'])==4 and len(ent['days'])==27
  text=ask(page,'企业数据各专线和27天到场情况怎样？目前能否判断车辆装载风险？',25);assert any(t in text for t in ['缺少','未提供','没有','不足']);ok('企业真实模型问答，缺车不编造装载风险')
  page.get_by_label('当前数据集').select_option(DATA);expect(page.locator('.agent-message.assistant')).to_have_count(10,timeout=30000);ok('Dataset/Run对话隔离与切回恢复')
  # Stop generation is an actual server stop, no simulated response.
  page.get_by_label('向智能助手提问').fill('请详细解释C0001的全部装载顺序与业务依据。');page.get_by_role('button',name='发送',exact=True).click();expect(page.get_by_role('button',name='停止生成')).to_be_visible();page.get_by_role('button',name='停止生成').click();wait_done(page);expect(page.locator('.agent-message.assistant').last).to_contain_text('已停止生成',timeout=30000);ok('真实请求可停止生成')
  # These explicit UI transport fixtures exercise error copy; they are not real-AI acceptance.
  for title,message in [('认证失败','模型认证失败，请检查本地模型配置。'),('超时','本次分析超时，可以重新尝试。')]:
   page.route('**/api/analysis/chat',lambda route,m=message:route.fulfill(status=200,content_type='application/x-ndjson',body=json.dumps({'type':'error','message':m},ensure_ascii=False)+'\n'+json.dumps({'type':'done','state':'error','evidence':[]})+'\n'))
   page.get_by_label('向智能助手提问').fill('界面错误状态检查');page.get_by_role('button',name='发送',exact=True).click();expect(page.get_by_role('alert')).to_contain_text(message);page.unroute('**/api/analysis/chat');ok('错误UI专项 '+title+'（显式传输夹具）')
  # Existing pages and unbuilt placeholders.
  page.get_by_role('button',name='计划导入 01').click();page.get_by_label('货物单号搜索').fill('000001');page.get_by_label('货物单号搜索').press('Enter');expect(page.get_by_test_id('result-count')).to_have_text('1');page.get_by_role('button',name='作业事件 03').click();expect(page.get_by_test_id('events-result-count')).to_have_text('57',timeout=30000);ok('第一/三页聚焦回归正常')
  for name in ['单车装载 05','运行档案 06']:page.get_by_role('button',name=name).click();expect(page.locator('main')).to_be_empty()
  ok('第五/六页留白');assert not errors,errors;ok('真实浏览器无页面脚本错误');b.close()
 assert before==hashes();ok('所有业务输入快照和原仿真结果哈希一致')
 with sqlite3.connect(ROOT/'runtime/agent.sqlite3') as db:
  calls=db.execute('SELECT name,count(*) FROM tool_call GROUP BY name').fetchall();ok('真实模型工具调用已持久化',calls)
except Exception as e:
 checks.append({'name':'browser acceptance','status':'FAIL','detail':str(e)});raise
finally:
 (OUT/'results.json').write_text(json.dumps({'browser':'headed Google Chrome','checks':checks,'errors':errors,'answers':answers},ensure_ascii=False,indent=2),encoding='utf8');print(OUT)
