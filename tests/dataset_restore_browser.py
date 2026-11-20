"""Read-only browser regression for remembered and explicitly linked datasets."""
import os
from playwright.sync_api import sync_playwright, expect

BASE = os.getenv('SHOWCASE_TEST_URL', 'http://127.0.0.1:8611')
OLD = 'DS-STALE-TEST'
GOOD = 'DS-ACTIVE-TEST'
CATALOG = [{'id': GOOD, 'version': 1, 'filename': '回归测试.xlsx', 'source_label': '测试'}]
PLAN = {'dataset_id': GOOD, 'version': 1, 'filename': '回归测试.xlsx',
        'source_label': '测试', 'source_kind': 'TEST', 'source_description': '',
        'cargo': [], 'vehicles': [], 'issues': [], 'mode': 'SIMULATION'}
MESSAGE = '数据集不存在或已永久删除。'

def remembered(page):
    return page.evaluate("localStorage.getItem('showcase.dataset')")

def setup(browser, status, code, saved=OLD, suffix=''):
    ctx = browser.new_context()
    if saved:
        ctx.add_init_script(f"localStorage.setItem('showcase.dataset', '{saved}')")
    page = ctx.new_page()
    ctx.route('**/api/datasets', lambda r: r.fulfill(json=CATALOG))
    ctx.route('**/api/runs', lambda r: r.fulfill(json=[]))
    ctx.route('**/api/datasets/'+GOOD, lambda r: r.fulfill(json=PLAN))
    ctx.route('**/api/datasets/'+OLD, lambda r: r.fulfill(status=status,
        json={'code': code, 'error': MESSAGE, 'dataset_ids': [OLD]}))
    with page.expect_response('**/api/datasets/'+OLD):
        page.goto(BASE+'/#page-0'+suffix)
    return ctx, page

with sync_playwright() as p:
    browser = p.chromium.launch(channel='chrome', headless=True)
    for status, code in [(404, 'DATASET_NOT_FOUND'), (409, 'DATASET_TRASHED')]:
        ctx, page = setup(browser, status, code)
        expect(page.get_by_role('heading', name='计划导入')).to_be_visible(timeout=3000)
        expect(page.get_by_role('alert')).to_have_count(0)
        page.wait_for_function("!localStorage.getItem('showcase.dataset')")
        page.get_by_label('当前数据集').select_option(GOOD)
        expect(page.get_by_label('当前数据集')).to_have_value(GOOD)
        assert remembered(page)==GOOD
        ctx.close()

    ctx, page = setup(browser, 404, 'DATASET_NOT_FOUND', GOOD, '?dataset='+OLD)
    expect(page.get_by_role('alert')).to_contain_text(MESSAGE)
    assert remembered(page)==GOOD
    page.get_by_label('当前数据集').select_option(GOOD)
    expect(page.get_by_role('heading', name='计划导入')).to_be_visible()
    expect(page.get_by_label('当前数据集')).to_have_value(GOOD)
    expect(page).not_to_have_url(BASE+'/#page-0?dataset='+OLD)
    ctx.close()

    ctx, page = setup(browser, 503, 'TEMPORARY_FAILURE')
    expect(page.get_by_role('status')).to_contain_text(MESSAGE)
    assert remembered(page)==OLD
    ctx.close()
    ctx = browser.new_context()
    ctx.add_init_script(f"""localStorage.setItem('showcase.dataset', '{OLD}');
        const originalFetch = window.fetch;
        window.fetch = (path, ...args) => path === '/api/datasets/{OLD}'
            ? new Promise(resolve => window.resolveStale = () => resolve(new Response(
                JSON.stringify({{code: 'DATASET_NOT_FOUND', error: 'stale error', dataset_ids: ['{OLD}']}}),
                {{status: 404}})))
            : originalFetch(path, ...args);""")
    ctx.route('**/api/datasets', lambda r: r.fulfill(json=CATALOG))
    ctx.route('**/api/runs', lambda r: r.fulfill(json=[]))
    ctx.route('**/api/datasets/'+GOOD, lambda r: r.fulfill(json=PLAN))
    page = ctx.new_page()
    page.goto(BASE+'/#page-0')
    page.wait_for_function('typeof window.resolveStale === "function"')
    page.get_by_label('当前数据集').select_option(GOOD)
    expect(page.get_by_label('当前数据集')).to_have_value(GOOD)
    page.evaluate('async () => { window.resolveStale(); await new Promise(requestAnimationFrame); }')
    expect(page.get_by_role('alert')).to_have_count(0)
    assert remembered(page)==GOOD
    ctx.close()
    print('PASS: stale startup state, explicit link, reselection, transient failure and late response.')
