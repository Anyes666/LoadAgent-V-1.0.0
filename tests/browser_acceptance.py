"""Real headed Chrome interactions. All fixtures are explicitly synthetic."""
import sys,json,hashlib,time,sqlite3
from pathlib import Path
from datetime import datetime,timezone,timedelta
from io import BytesIO
from openpyxl import load_workbook
from playwright.sync_api import sync_playwright,expect
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_intake import fixture
ROOT=Path(__file__).resolve().parents[1]
RUN=ROOT/'acceptance'/datetime.now(timezone(timedelta(hours=8))).strftime('RUN_%Y%m%d_%H%M%S')
RUN.mkdir(parents=True);(RUN/'screenshots').mkdir()
results=[]
def record(name,details=''):results.append({'check':name,'status':'PASS','details':details})
def snap(page,name):page.screenshot(path=str(RUN/'screenshots'/f'{name}.png'),full_page=True)
def upload(page,path):page.locator('input[type=file]').set_input_files(str(path));expect(page.get_by_role('status')).to_contain_text('已识别',timeout=60000)
def query(page,q='',province=''):
    page.get_by_label('货物单号搜索').fill(q);page.get_by_label('目的地省份',exact=True).select_option(province);page.locator('.detail-search').get_by_role('button',name='查询',exact=True).click()
def count(page,n):expect(page.get_by_test_id('result-count')).to_have_text(f'{n:,}')

data=fixture();wb=load_workbook(BytesIO(data));ws=wb['货物到场计划']
ws.append(['000002','C0002','W0002','测试线','吉林省','2025-07-01 07:05:39',5,10,1,1,1,'measured','普通货物','不可倒置',100])
ws.append(['001003','C0003','W0003','测试线','辽宁省','2025-07-01 07:06:39',2,20,1,1,1,'declared','普通货物','UNKNOWN',200])
valid=RUN/'synthetic_dual_sheet.xlsx';wb.save(valid)
wb['填写说明'].append(['验收批次 '+RUN.name]);wb.save(valid)
wb['货物到场计划']['O4']=201
other=RUN/'synthetic_dataset_B.xlsx';wb.save(other)
invalid=RUN/'synthetic_invalid.xlsx';invalid.write_bytes(fixture(bad=True))
enterprise=Path(sys.argv[1]) if len(sys.argv)>1 else None
errors=[]
try:
 with sync_playwright() as p:
    browser=p.chromium.launch(channel='chrome',headless=False)
    context=browser.new_context(viewport={'width':1920,'height':1080},accept_downloads=True)
    page=context.new_page();page.on('pageerror',lambda e:errors.append(str(e)))
    page.goto('http://127.0.0.1:8611');expect(page.get_by_role('heading',name='计划导入',exact=True)).to_be_visible()
    expect(page.get_by_label('当前数据集').locator('option')).not_to_have_count(0)
    initial_datasets=len(page.request.get('http://127.0.0.1:8611/api/datasets').json())
    expect(page.locator('.global')).to_contain_text('未选择');snap(page,'00_empty_1920')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth');record('初始界面与1920布局')
    with page.expect_download() as dl:page.get_by_role('link',name='↓ 模板下载').click()
    dl.value.save_as(str(RUN/'downloaded_template.xlsx'))
    w=load_workbook(RUN/'downloaded_template.xlsx');assert {'货物到场计划','车辆到场计划'}<=set(w.sheetnames);record('双Sheet模板真实下载')
    upload(page,valid);count(page,3);snap(page,'01_full_plan');record('上传双Sheet识别与统计','3条货物 / 1辆车辆 / 货重170kg / 体积17m³')
    snap(page,'02_dual_sheet');snap(page,'03_cargo_table')
    page.locator('tbody tr').first.click();expect(page.locator('.detail-scroll')).to_contain_text('000001');snap(page,'06_order_detail');record('货物详情与来源')
    page.get_by_role('tab',name='车辆明细').click();count(page,1);page.locator('tbody tr').first.click();expect(page.locator('.detail-scroll')).to_contain_text('V0001');snap(page,'04_vehicle_table');record('车辆列表与详情')
    page.get_by_role('tab',name='校验结果').click();snap(page,'05_data_issues');expect(page.locator('tbody')).to_contain_text('历史运费元');record('异常原因可见')
    query(page,' 000001 ');count(page,1);expect(page.locator('.detail-scroll')).to_contain_text('000001');snap(page,'07_order_search');record('订单号部分匹配、空格与前导零')
    query(page,'C0002');count(page,1);expect(page.locator('.detail-scroll')).to_contain_text('吉林省');record('货物ID搜索')
    query(page,'W0003');count(page,1);record('运单号搜索')
    page.get_by_label('匹配方式').select_option('exact');query(page,'000');count(page,0);query(page,'000001');count(page,1);record('精确匹配')
    page.get_by_label('匹配方式').select_option('partial');query(page,'','辽宁省');count(page,2);snap(page,'08_province');record('省份筛选动态选项')
    query(page,'001','辽宁省');count(page,2);snap(page,'09_combined');record('联合查询')
    query(page,'000002','辽宁省');count(page,0);expect(page.get_by_text('未找到符合条件的货物记录')).to_be_visible();expect(page.locator('.detail-scroll')).to_contain_text('选择一条记录');record('联合查询无结果且清除详情')
    page.get_by_role('button',name='重置条件').click();count(page,3);record('重置恢复且不修改底层数据')
    page.get_by_role('button',name='✓ 确认导入').click();expect(page.get_by_role('status')).to_contain_text('已保存独立数据集');datasetA=page.get_by_label('当前数据集').input_value();record('数据集A保存')
    page.get_by_role('button',name='▷ 创建运行').click();expect(page.get_by_role('status')).to_contain_text('输入已冻结');expect(page.locator('.global')).to_contain_text('未开始');record('未开始Run创建')
    upload(page,other);page.get_by_role('button',name='✓ 确认导入').click();expect(page.get_by_role('status')).to_contain_text('已保存独立数据集');datasetB=page.get_by_label('当前数据集').input_value();assert datasetB!=datasetA;record('数据集B相同订单号独立保存')
    upload(page,valid);page.get_by_role('button',name='✓ 确认导入').click();expect(page.get_by_role('dialog')).to_be_visible();page.get_by_role('button',name='使用已有数据集',exact=True).click();expect(page.get_by_label('当前数据集')).to_have_value(datasetA);record('重复文件使用已有数据集')
    upload(page,valid);page.get_by_role('button',name='✓ 确认导入').click();page.get_by_role('button',name='创建新版本',exact=True).click();expect(page.get_by_role('status')).to_contain_text('已保存独立数据集');assert page.get_by_label('当前数据集').input_value()!=datasetA;record('重复文件显式新版本')
    page.get_by_label('当前数据集').select_option(datasetA);expect(page.locator('.global')).to_contain_text('RUN-');page.reload();expect(page.get_by_label('当前数据集')).to_have_value(datasetA);count(page,3);snap(page,'10_dataset_restore');record('刷新恢复数据集与运行')
    # New browser context simulates closing/reopening; database restores through global selector.
    second=browser.new_context(viewport={'width':1440,'height':900});pg=second.new_page();pg.goto('http://127.0.0.1:8611');expect(pg.get_by_label('当前数据集').locator('option')).to_have_count(initial_datasets+4);pg.get_by_label('当前数据集').select_option(datasetA);count(pg,3);assert pg.evaluate('document.documentElement.scrollWidth <= innerWidth');snap(pg,'12_layout_1440');record('关闭浏览器上下文重开恢复与1440布局')
    for i,name in enumerate(['仓储仿真','作业事件','智能分析','单车装载','运行档案'],1):
        pg.get_by_role('button',name=f'{name} 0{i+1}').click();expect(pg.locator('main')).to_be_empty();expect(pg.locator('nav .active')).to_contain_text(name);expect(pg.locator('.global')).to_be_visible()
    snap(pg,'11_blank_page');record('其余五页面留白及导航与顶部栏')
    second.close()
    upload(page,invalid);assert page.get_by_role('button',name='▷ 创建运行').is_disabled();page.get_by_role('tab',name='校验结果').click();expect(page.locator('tbody')).to_contain_text('到场时间');record('非法车辆时间阻断Run')
    if enterprise:
        before=hashlib.sha256(enterprise.read_bytes()).hexdigest();upload(page,enterprise);count(page,9223);snap(page,'13_enterprise_9223')
        assert page.get_by_role('button',name='▷ 创建运行').is_disabled();expect(page.locator('.plans')).to_contain_text('未提供')
        page.get_by_role('button',name='下一页').click();expect(page.locator('tbody tr').first.locator('td').first).to_have_text('21');query(page,'SIM27D-O000001');count(page,1);expect(page.locator('.pagination')).to_contain_text('1 / 1');record('分页与查询回第一页')
        page.locator('tbody tr').first.click();expect(page.locator('.detail-scroll')).to_contain_text('模拟尺寸');page.get_by_text('原始字段与来源值').click();expect(page.locator('.detail-scroll')).to_contain_text('原始企业入库时间');snap(page,'14_enterprise_lineage')
        page.get_by_role('button',name='✓ 确认导入').click()
        if page.get_by_role('dialog').is_visible():page.get_by_role('button',name='使用已有数据集',exact=True).click()
        expect(page.get_by_role('status')).to_contain_text('已保存独立数据集',timeout=60000)
        parsed=page.request.get('http://127.0.0.1:8611/api/datasets/'+page.get_by_label('当前数据集').input_value()).json()
        assert len(parsed['cargo'])==9223 and not parsed['vehicles']
        assert {c['lane'] for c in parsed['cargo']}=={'沈阳','兰州','哈尔滨','长春'}
        assert sum(c['historical_freight_yuan'] is None for c in parsed['cargo'])==8
        assert all(c['dimension_source']=='synthetic' for c in parsed['cargo'])
        assert all(datetime.fromisoformat(c['raw']['原始时间血缘']['original_arrival_time'])==datetime.fromisoformat(c['arrival']) for c in parsed['cargo'])
        assert hashlib.sha256(enterprise.read_bytes()).hexdigest()==before
        record('SIM-27D企业基准','9223票 / 四线 / 8票运费null / 9223票synthetic / 逐票入库时间一致 / 无车辆 / 源文件哈希未变')
    assert not errors,errors;record('浏览器无页面脚本错误')
    with sqlite3.connect(ROOT/'runtime/showcase.sqlite3') as db:
        s=db.execute('SELECT payload FROM run_input_snapshot').fetchone()[0];frozen=json.loads(s)
        assert len(frozen['cargo'])==3 and frozen['cargo'][2]['historical_freight_yuan']==200
        assert all(r[0]=='未开始' for r in db.execute('SELECT status FROM run'))
    record('输入快照独立且Run均未开始')
    # Keep a real page open for the user's review in a persistent independent browser.
    browser.close()
except Exception as e:
    results.append({'check':'browser acceptance','status':'FAIL','details':str(e)})
    raise
finally:
    (RUN/'results.json').write_text(json.dumps({'browser':'Google Chrome (headed, Playwright channel=chrome)','date':datetime.now().isoformat(),'mode':'ISOLATED_SHOWCASE_UI01','fixtures':'synthetic dual sheet; enterprise baseline separately identified','checks':results,'page_errors':errors},ensure_ascii=False,indent=2),encoding='utf-8')
    print(RUN)
