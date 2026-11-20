from pathlib import Path
from datetime import datetime
import json,hashlib
from playwright.sync_api import sync_playwright,expect
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'acceptance'/datetime.now().strftime('UI04_COPY_%Y%m%d_%H%M%S');OUT.mkdir(parents=True)
DATA='DS-76ae80d79402';RUN='RUN-6fc2a100e1a6';checks=[];errors=[]
with sync_playwright() as p:
 b=p.chromium.launch(channel='chrome',headless=False);ctx=b.new_context(viewport={'width':1440,'height':900},permissions=['clipboard-read','clipboard-write']);page=ctx.new_page();page.on('pageerror',lambda e:errors.append(str(e)))
 model=page.request.get('http://127.0.0.1:8611/api/warehouse/result?key='+RUN).json();old=model['cursor'];departure=next(e for e in model['events'] if e['kind']=='DEPARTURE')
 inputs=hashlib.sha256((ROOT/'runtime/showcase.sqlite3').read_bytes()).hexdigest();agent=hashlib.sha256((ROOT/'runtime/agent.sqlite3').read_bytes()).hexdigest()
 def analysis():
  page.goto(f'http://127.0.0.1:8611/#page-3?dataset={DATA}&key={RUN}');expect(page.locator('.analysis-summary')).to_contain_text('条货物记录',timeout=30000);expect(page.locator('.agent-message.assistant')).to_have_count(14,timeout=30000)
 def seek(at):
  # Use the existing scene jump and real keyboard seek, never change algorithm results.
  page.goto(f'http://127.0.0.1:8611/#page-1?dataset={DATA}&key={RUN}&event={departure["id"]}');expect(page.get_by_label('全局仿真时间轴')).to_have_value(str(int(departure['at'])),timeout=30000)
  slider=page.get_by_label('全局仿真时间轴');delta=round(at-departure['at']);slider.focus()
  for _ in range(abs(delta)):slider.press('ArrowRight' if delta>0 else 'ArrowLeft')
  page.wait_for_timeout(600)
 seek(departure['at']);analysis();cards=page.locator('.analysis-summary');expect(cards).to_contain_text('订单：3单');expect(cards).to_contain_text('17件 · 实际装载件数（仿真）');expect(cards).to_contain_text('装载位置：17个');expect(cards).to_contain_text('0项必填字段缺失');checks.append('完成时刻：3条货物记录、3单、17件仿真装载、17个装载位置')
 text=page.locator('body').inner_text();assert 'query_placements' not in text and 'exact_load_sequences' not in text and 'synthetic' not in page.locator('.professional-panel').inner_text();checks.append('历史回答与左侧文案转换，不暴露内部名称')
 # Inspect all restored answer DOM, including offscreen messages.
 answers=page.locator('.message-content').all_inner_texts();assert any('装载明细查询' in x or '逐件装载顺序记录' in x for x in answers)
 page.locator('.agent-message.assistant').last.get_by_role('button',name='复制回答').click();expect(page.get_by_text('已复制回答',exact=True)).to_be_visible();copied=page.evaluate('navigator.clipboard.readText()');assert 'query_placements' not in copied and 'exact_load_sequences' not in copied;checks.append('复制回答同样使用业务用语')
 page.get_by_role('tab',name='风险提示',exact=True).click()
 if not page.locator('.risk-card.selected').count():page.get_by_role('button',name='使用模拟尺寸',exact=False).first.click()
 expect(page.locator('.risk-card.selected')).to_contain_text('模拟生成尺寸');expect(page.locator('.risk-detail')).to_contain_text('该项属于数据属性检查，不对应独立作业事件');checks.append('模拟尺寸与数据属性检查措辞更新')
 msg=page.locator('.agent-message.assistant').filter(has=page.locator('details')).last;msg.locator('summary').click();assert '关联规划装载事件' in page.locator('body').inner_text() or '关联货物放置事件' in page.locator('body').inner_text();checks.append('关联事件证据使用业务名称，原事件ID保留')
 for w,h in [(1440,900),(1920,1080)]:
  page.set_viewport_size({'width':w,'height':h});assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');sizes=page.locator('.message-content,.analysis-refs button,.inline-evidence,.risk-card>p,.analysis-fields').evaluate_all('(ns)=>ns.map(n=>parseFloat(getComputedStyle(n).fontSize))');assert all(x>=13 for x in sizes);box=page.locator('.agent-composer').bounding_box();assert box['y']+box['height']<=h+1;page.screenshot(path=str(OUT/f'updated_{w}.png'),full_page=True)
 checks.append('两个分辨率正文和证据均至少13px，无溢出，固定输入框正常')
 # Rewind to screenshot's original mid-loading instant: only 8 physical units are complete.
 mid=model['vehicles'][0]['load_start']+25;seek(mid);analysis();expect(page.locator('.analysis-summary')).to_contain_text('8件 · 实际装载件数（仿真）');expect(page.locator('.analysis-summary')).to_contain_text('装载位置：17个');checks.append('08:00:25按实际放置事件显示8件，规划装载位置仍为17个')
 page.screenshot(path=str(OUT/'mid_loading_1440_or_1920.png'),full_page=True)
 # Restore original persisted cursor through existing progress API after UI checks.
 response=page.request.post('http://127.0.0.1:8611/api/warehouse/progress',data={'key':RUN,'at':old});assert response.ok
 assert hashlib.sha256((ROOT/'runtime/showcase.sqlite3').read_bytes()).hexdigest()==inputs;assert hashlib.sha256((ROOT/'runtime/agent.sqlite3').read_bytes()).hexdigest()==agent;checks.append('输入数据库及原始对话文件哈希未变，游标已恢复')
 assert not errors,errors;b.close()
(OUT/'results.json').write_text(json.dumps({'status':'PASS','browser':'headed Google Chrome','checks':checks,'page_errors':errors},ensure_ascii=False,indent=2),encoding='utf8');print(OUT)
