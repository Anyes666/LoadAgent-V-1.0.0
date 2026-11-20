"""Targeted UI polish checks in real Chrome; no dataset writes."""
import json,hashlib
from pathlib import Path
from datetime import datetime
from playwright.sync_api import sync_playwright,expect
ROOT=Path(__file__).resolve().parents[1]
out=ROOT/'acceptance'/datetime.now().strftime('POLISH_%Y%m%d_%H%M%S');out.mkdir(parents=True)
before=hashlib.sha256((ROOT/'runtime/showcase.sqlite3').read_bytes()).hexdigest()
checks=[]
with sync_playwright() as p:
    browser=p.chromium.launch(channel='chrome',headless=False)
    page=browser.new_page(viewport={'width':1920,'height':1080})
    page.goto('http://127.0.0.1:8611')
    datasets=page.request.get('http://127.0.0.1:8611/api/datasets').json()
    demo=next(d for d in datasets if d['source_kind']=='SYNTHETIC_DEMO' and d['filename']=='synthetic_dual_sheet.xlsx')
    page.get_by_label('当前数据集').select_option(demo['id'])
    expect(page.get_by_test_id('result-count')).to_have_text('3')
    expect(page.get_by_label('数据来源类型')).to_contain_text('合成演示数据')
    expect(page.locator('.filters input[type=text]')).to_have_count(0)
    expect(page.locator('.filters input:not([type])')).to_have_count(0)
    expect(page.get_by_placeholder('输入运单号、订单号或货物ID')).to_have_count(1)
    assert 'SHOWCASE · UI 01' not in page.locator('body').inner_text()
    assert 'DATA PREPARATION / 01' not in page.locator('body').inner_text()
    checks.extend(['单一编号搜索入口','准确的三编号占位文字','移除内部开发标识','合成演示数据明确标记'])
    page.get_by_label('货物单号搜索').fill('001');page.get_by_label('目的地省份',exact=True).select_option('辽宁省')
    page.get_by_label('货物单号搜索').press('Enter');expect(page.get_by_test_id('result-count')).to_have_text('2')
    page.get_by_label('专线筛选').select_option('测试线');expect(page.get_by_test_id('result-count')).to_have_text('2')
    page.get_by_label('到场日期').fill('2025-07-02');expect(page.get_by_test_id('result-count')).to_have_text('0')
    page.get_by_label('到场日期').fill('2025-07-01');expect(page.get_by_test_id('result-count')).to_have_text('2')
    checks.append('右侧编号和省份与中央专线日期同时联动')
    page.get_by_role('button',name='↻ 重置全部条件').click();expect(page.get_by_test_id('result-count')).to_have_text('3')
    expect(page.get_by_label('货物单号搜索')).to_have_value('');expect(page.get_by_label('目的地省份',exact=True)).to_have_value('')
    checks.append('中央重置同步清空右侧条件')
    page.locator('tbody tr').first.click()
    for width,height in [(1920,1080),(1440,900)]:
        page.set_viewport_size({'width':width,'height':height})
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        page.screenshot(path=str(out/f'demo_{width}.png'),full_page=True)
    checks.append('两种桌面分辨率无横向溢出')
    enterprise=next(d for d in datasets if d['source_kind']=='ENTERPRISE_HISTORICAL')
    page.get_by_label('当前数据集').select_option(enterprise['id'])
    expect(page.get_by_test_id('result-count')).to_have_text('9,223')
    expect(page.get_by_label('数据来源类型')).to_contain_text('企业历史数据')
    expect(page.get_by_label('数据来源类型')).to_contain_text('尺寸为模拟尺寸')
    expect(page.get_by_label('数据来源类型')).not_to_contain_text('合成演示数据')
    page.locator('tbody tr').first.click();page.screenshot(path=str(out/'enterprise_1440.png'),full_page=True)
    checks.append('企业历史货物与模拟尺寸分别标记')
    for name in ['仓储仿真 02','作业事件 03','智能分析 04','单车装载 05','运行档案 06']:
        page.get_by_role('button',name=name).click();expect(page.locator('main')).to_be_empty()
    checks.append('其余五页仍为空白')
    browser.close()
assert hashlib.sha256((ROOT/'runtime/showcase.sqlite3').read_bytes()).hexdigest()==before
checks.append('浏览器检查前后数据库文件SHA256一致')
(out/'results.json').write_text(json.dumps({'status':'PASS','browser':'Google Chrome headed','checks':checks,'database_sha256':before},ensure_ascii=False,indent=2),encoding='utf8')
print(out)
