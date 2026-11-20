import json,sys
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
ROOT=Path(__file__).resolve().parents[1]
out=ROOT/'acceptance/RUN_20261104_224126'
with sync_playwright() as p:
    browser=p.chromium.launch(channel='chrome',headless=False)
    ctx=browser.new_context(viewport={'width':1920,'height':1080})
    page=ctx.new_page();page.goto('http://127.0.0.1:8611')
    datasets=page.request.get('http://127.0.0.1:8611/api/datasets').json()
    saved=[d for d in datasets if d['filename']=='synthetic_dual_sheet.xlsx'][-1]
    page.get_by_label('当前数据集').select_option(saved['id'])
    expect(page.get_by_test_id('result-count')).to_have_text('3')
    expect(page.locator('.global')).to_contain_text('RUN-')
    page.locator('tbody tr').first.click()
    for width,height in [(1920,1080),(1440,900)]:
        page.set_viewport_size({'width':width,'height':height})
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        assert page.locator('.pagination').bounding_box()['y']+page.locator('.pagination').bounding_box()['height']<=height
        expect(page.locator('.detail-scroll')).to_contain_text('000001')
        page.screenshot(path=str(out/'screenshots'/f'15_final_layout_{width}.png'),full_page=True)
    enterprise=next(d for d in datasets if d['filename'].startswith('SIM-27D-4LANE'))
    page.get_by_label('当前数据集').select_option(enterprise['id']);expect(page.get_by_test_id('result-count')).to_have_text('9,223')
    page.locator('tbody tr').first.click();page.screenshot(path=str(out/'screenshots/16_enterprise_restored.png'),full_page=True)
    assert page.get_by_role('button',name='▷ 创建运行').is_disabled()
    (out/'restart_layout.json').write_text(json.dumps({'status':'PASS','browser':'headed Chrome','restart':'API process terminated and relaunched on same independent database; browser restored both synthetic dataset and 9223 enterprise records','viewports':[[1920,1080],[1440,900]],'pagination_inside_viewport':True,'horizontal_overflow':False},ensure_ascii=False,indent=2),encoding='utf8')
    browser.close()
