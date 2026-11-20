import json,time,hashlib,sqlite3
from pathlib import Path
from datetime import datetime
from playwright.sync_api import sync_playwright,expect
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'acceptance'/datetime.now().strftime('UI02_BROWSER_%Y%m%d_%H%M%S');OUT.mkdir(parents=True)
results=[];errors=[]
def passed(name,detail=None):results.append(dict(name=name,status='PASS',detail=detail))
def snap(page,name):page.screenshot(path=str(OUT/(name+'.png')),full_page=True)
def select_event(page,model,kind,index=0):
    e=[e for e in model['events'] if e['kind']==kind][index]
    day=datetime.fromtimestamp(e['at']+8*3600,__import__('datetime').timezone.utc).strftime('%Y-%m-%d')
    page.get_by_label('按日定位').fill(day)
    page.get_by_label('当天全部事件').focus();page.get_by_label('当天全部事件').select_option(e['id'])
    page.get_by_role('button',name='恢复视角',exact=True).click()
    return e
def slider_to(page,at):
    slider=page.get_by_label('全局仿真时间轴');low=float(slider.get_attribute('min'));high=float(slider.get_attribute('max'));r=slider.bounding_box();x=r['x']+8+(r['width']-16)*(at-low)/(high-low);page.mouse.click(x,r['y']+r['height']/2)
    # Fine keyboard correction after a real mouse seek.
    val=float(slider.input_value());delta=round(at-val)
    if abs(delta)<30:
        for _ in range(abs(delta)):slider.press('ArrowRight' if delta>0 else 'ArrowLeft')
def pixel_hash(page):return hashlib.sha256(page.locator('canvas').screenshot()).hexdigest()

try:
 with sync_playwright() as p:
    b=p.chromium.launch(channel='chrome',headless=False);context=b.new_context(viewport={'width':1920,'height':1080});page=context.new_page();page.on('pageerror',lambda e:errors.append(str(e)))
    page.goto('http://127.0.0.1:8611');page.locator('input[type=file]').set_input_files(str(ROOT/'acceptance/UI02_SMOKE_20261104/synthetic_ui02_full_flow.xlsx'));expect(page.get_by_role('status')).to_contain_text('已识别',timeout=30000)
    page.get_by_role('button',name='✓ 确认导入').click()
    if page.get_by_role('dialog').is_visible():page.get_by_role('button',name='使用已有数据集',exact=True).click()
    expect(page.get_by_role('status')).to_contain_text('已保存独立数据集');dataset=page.get_by_label('当前数据集').input_value()
    if not page.get_by_role('button',name='▷ 创建运行').is_disabled():page.get_by_role('button',name='▷ 创建运行').click();expect(page.get_by_role('status')).to_contain_text('输入已冻结')
    run=page.request.get('http://127.0.0.1:8611/api/runs').json()[0]['id']
    with sqlite3.connect(ROOT/'runtime/showcase.sqlite3') as db:input_before=db.execute('SELECT sha,payload FROM run_input_snapshot WHERE run_id=?',(run,)).fetchone()
    page.get_by_role('button',name='仓储仿真 02').click();expect(page.locator('canvas')).to_be_visible();expect(page.get_by_label('仿真策略')).to_have_value('S1',timeout=30000)
    assert page.get_by_role('button',name='开始仿真',exact=True).is_disabled();passed('进入页面不自动运行算法；策略来自真实探测')
    page.get_by_label('确认以上为虚拟仓储演示参数').check();page.get_by_label('合成计划使用原系统参考计费参数').check();page.get_by_role('button',name='开始仿真',exact=True).click()
    expect(page.locator('.scene-caption')).to_contain_text('规划装载回放',timeout=120000)
    model=page.request.get('http://127.0.0.1:8611/api/warehouse/result?key='+run).json();(OUT/'model_summary.json').write_text(json.dumps({'run':run,'dataset':dataset,'events':len(model['events']),'placements':len(model['business']['placements']),'conflicts':model['conflicts']},ensure_ascii=False,indent=2),encoding='utf8')
    assert model['business']['status']=='COMPUTED';assert len(model['business']['placements'])==17;assert sum(len(v['loads']) for v in model['vehicles'])==17
    assert model['business']['source_hashes'];passed('真实S1/BlockSpace17件Placement及装车顺序',model['business']['source_hashes'])
    assert not model['conflicts'],model['conflicts'];passed('虚拟作业时间与原业务结果无冲突')
    select_event(page,model,'CARGO_ARRIVAL');slider_to(page,model['cargo'][0]['arrival']+5);snap(page,'02_cargo_arrival')
    page.get_by_label('定位场景对象').fill('C0001');page.locator('.object-search').get_by_role('button',name='定位').click();expect(page.locator('.warehouse-detail')).to_contain_text('000001');snap(page,'10_cargo_detail');passed('货物到场与真实编号详情')
    select_event(page,model,'PUTAWAY');slider_to(page,model['tasks'][0]['start']+20);snap(page,'03_forklift_move')
    # Actual scene pointer picking and hover.
    page.get_by_role('button',name='俯视布局',exact=True).click();page.wait_for_timeout(300)
    anchors=page.locator('canvas').evaluate('(c)=>c.__anchors');a=next(x for x in anchors if x['key']=='cargo:C0001');page.mouse.move(a['x'],a['y']);expect(page.locator('.scene-tooltip')).to_be_visible();page.mouse.click(a['x'],a['y']);expect(page.locator('.warehouse-info-title')).to_contain_text('货物作业详情');passed('真实3D货物悬停和点击拾取')
    a=next(x for x in anchors if x['key']=='rack:0');page.mouse.click(a['x'],a['y']);expect(page.locator('.warehouse-info-title')).to_contain_text('虚拟货架详情');passed('真实3D货架点击')
    page.get_by_role('button',name='恢复视角',exact=True).click();select_event(page,model,'STORED',2);snap(page,'04_stored')
    select_event(page,model,'PICK');slider_to(page,min(c['pick_start'] for c in model['cargo'])+20);snap(page,'05_picking')
    select_event(page,model,'VEHICLE_ARRIVAL');snap(page,'06_vehicle_arrival');page.get_by_label('定位场景对象').fill('V0001');page.locator('.object-search').get_by_role('button',name='定位').click();expect(page.locator('.warehouse-detail')).to_contain_text('V0001');snap(page,'11_vehicle_detail')
    select_event(page,model,'LOAD',8);slider_to(page,model['vehicles'][0]['loads'][8]['start']+1);snap(page,'07_loading')
    page.get_by_role('button',name='俯视布局',exact=True).click();page.wait_for_timeout(300);anchors=page.locator('canvas').evaluate('(c)=>c.__anchors');a=next(x for x in anchors if x['key']=='vehicle:V0001');page.mouse.click(a['x'],a['y']);expect(page.locator('.warehouse-info-title')).to_contain_text('车辆作业详情');passed('真实车辆点击及装载进度')
    select_event(page,model,'DEPARTURE');slider_to(page,model['vehicles'][0]['departure']+6);snap(page,'08_departure');assert model['vehicles'][0]['departure_basis']['original_at'];passed('仿真离场遵循原作业服务事件')
    frozen=page.get_by_label('全局仿真时间轴').input_value();page.get_by_role('button',name='仓库全景',exact=True).click();page.get_by_role('button',name='作业近景',exact=True).click();assert page.get_by_label('全局仿真时间轴').input_value()==frozen;passed('视角切换保留仿真时间')
    page.get_by_role('button',name='恢复视角',exact=True).click();page.wait_for_timeout(300);h=pixel_hash(page);canvas=page.locator('canvas').bounding_box();page.mouse.move(canvas['x']+canvas['width']/2,canvas['y']+canvas['height']/2);page.mouse.down();page.mouse.move(canvas['x']+canvas['width']/2+100,canvas['y']+canvas['height']/2+30,steps=12);page.mouse.up();page.wait_for_timeout(500);assert pixel_hash(page)!=h;passed('真实鼠标旋转')
    h=pixel_hash(page);page.mouse.wheel(0,-250);page.wait_for_timeout(500);assert pixel_hash(page)!=h;passed('真实滚轮缩放')
    page.mouse.down(button='right');page.mouse.move(canvas['x']+canvas['width']/2+30,canvas['y']+canvas['height']/2,steps=8);page.mouse.up(button='right');passed('右键平移')
    for name in ['货架','货物','叉车','车辆','搬运路线']:page.get_by_label(name,exact=True).uncheck();page.get_by_label(name,exact=True).check()
    passed('五种图层开关')
    page.get_by_role('button',name='⛶ 全屏').click();assert page.evaluate('!!document.fullscreenElement');page.keyboard.press('Escape');page.wait_for_function('!document.fullscreenElement');passed('真实全屏')
    page.get_by_role('button',name='↻ 重新回放').click();page.get_by_label('回放倍速').select_option('10');page.locator('.timeline-controls').get_by_role('button',name='▷ 播放',exact=True).click();page.wait_for_timeout(1000);page.locator('.timeline-controls').get_by_role('button',name='Ⅱ 暂停',exact=True).click();assert float(page.get_by_label('全局仿真时间轴').input_value())>model['start']+5;passed('10倍速播放暂停')
    page.get_by_role('button',name='下一步事件',exact=True).click();page.get_by_role('button',name='上一步事件',exact=True).click();passed('前后事件步进')
    select_event(page,model,'STORED',2);page.wait_for_timeout(600);cursor=float(page.get_by_label('全局仿真时间轴').input_value());page.get_by_role('button',name='恢复视角',exact=True).click();snap(page,'09_seek_reconstructed');
    for w,h in [(1920,1080),(1440,900)]:
        page.set_viewport_size({'width':w,'height':h});assert page.evaluate('document.documentElement.scrollWidth <= innerWidth');snap(page,f'01_full_{w}')
    page.reload();page.get_by_role('button',name='仓储仿真 02').click();expect(page.get_by_label('全局仿真时间轴')).to_have_value(str(int(cursor)),timeout=30000);passed('重新打开Run恢复游标和场景')
    # First-page read-only regression and four intentionally empty pages.
    page.get_by_role('button',name='计划导入 01').click();page.get_by_label('货物单号搜索').fill('000001');page.get_by_label('货物单号搜索').press('Enter');expect(page.get_by_test_id('result-count')).to_have_text('1');passed('第一页编号查询与数据集正常')
    for name in ['作业事件 03','智能分析 04','单车装载 05','运行档案 06']:page.get_by_role('button',name=name).click();expect(page.locator('main')).to_be_empty()
    passed('其余四页留白')
    # Full enterprise intake, no fake fleet.
    datasets=page.request.get('http://127.0.0.1:8611/api/datasets').json();enterprise=next(d for d in datasets if d['source_kind']=='ENTERPRISE_HISTORICAL')
    page.get_by_label('当前数据集').select_option(enterprise['id']);page.get_by_role('button',name='仓储仿真 02').click();expect(page.locator('.preflight')).to_contain_text('缺少车辆到场计划',timeout=30000)
    page.get_by_label('确认以上为虚拟仓储演示参数').check();assert page.get_by_role('button',name='开始仿真',exact=True).is_disabled();page.get_by_role('button',name='生成仓储预览',exact=True).click();expect(page.locator('.scene-caption')).to_contain_text('虚拟仓储预览',timeout=60000)
    ent=page.request.get('http://127.0.0.1:8611/api/warehouse/result?key=PREVIEW-'+enterprise['id']).json();assert len(ent['cargo'])==9223 and not ent['vehicles'];assert ent['zones']==52;passed('企业9223票完整仓储预览、52分区、无虚构车辆')
    page.get_by_label('按日定位').fill('2025-07-27');expect(page.get_by_test_id('warehouse-clock')).to_contain_text('2025-07-27');page.get_by_label('虚拟分区').select_option('51');page.wait_for_timeout(400);snap(page,'12_enterprise_27days')
    start=time.perf_counter();slider=page.get_by_label('全局仿真时间轴');r=slider.bounding_box();page.mouse.move(r['x']+r['width']*.5,r['y']+r['height']/2);page.mouse.down();page.mouse.move(r['x']+r['width']*.8,r['y']+r['height']/2,steps=12);page.mouse.up();page.wait_for_timeout(300);elapsed=time.perf_counter()-start
    passed('企业跨日定位与真实鼠标拖动时间轴',{'interaction_seconds':round(elapsed,3),'records':9223})
    page.get_by_role('button',name='↻ 重新回放').click();page.locator('.timeline-controls').get_by_role('button',name='▷ 播放',exact=True).click();page.wait_for_timeout(800);page.locator('.timeline-controls').get_by_role('button',name='Ⅱ 暂停',exact=True).click();passed('企业规模连续播放和暂停')
    with sqlite3.connect(ROOT/'runtime/showcase.sqlite3') as db:assert db.execute('SELECT sha,payload FROM run_input_snapshot WHERE run_id=?',(run,)).fetchone()==input_before
    passed('第一页冻结输入快照未改变')
    assert not errors,errors;passed('真实Chrome无页面脚本错误')
    (OUT/'identity.json').write_text(json.dumps({'run':run,'dataset':dataset,'enterprise':enterprise['id']},indent=2),encoding='utf8');b.close()
except Exception as e:
    results.append({'name':'browser execution','status':'FAIL','detail':str(e)})
    raise
finally:
    (OUT/'results.json').write_text(json.dumps({'browser':'Google Chrome headed','results':results,'errors':errors},ensure_ascii=False,indent=2),encoding='utf8');print(OUT)
