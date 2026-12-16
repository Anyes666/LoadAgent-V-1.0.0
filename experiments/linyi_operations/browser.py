"""Run on the actual offline research document using a temporary Chromium profile."""
import csv
import io
import re
import sys
from importlib.metadata import version
from playwright.sync_api import sync_playwright, expect
from experiments.linyi_automation.browser_check import CHROME
from .archive import CONTROL, check, read, digest, dump, parent

TITLE='临沂仓运研究.html'


def probe(file, folder, payload):
    check(file.resolve().is_relative_to(CONTROL.resolve()) and folder.resolve().is_relative_to(CONTROL.resolve()),
          'controlled browser check')
    folder.mkdir(exist_ok=False,parents=True)
    report=dict(status='FAILED',file=digest(file),playwright=version('playwright'),network=0,warnings=0,
                errors=0,tests=[],arms={},screens={},layouts=[],negative='NOT_TESTED')
    def mark(name):
        print(name,flush=True)
        report['tests'].append(name)
    def shot(label):
        dest=folder/(label+'.png')
        p.screenshot(path=str(dest),full_page=True,animations='disabled')
        report['screens'][dest.name]=digest(dest)
    def console_message(m):
        if m.type=='warning':
            report['warnings']+=1
        if m.type=='error':
            report['errors']+=1
    def err(_):
        report['errors']+=1
    def net(req):
        if req.url.split(':',1)[0] in ('http','https','ws','wss'):
            report['network']+=1
    def button(name):
        return p.get_by_role('button',name=name,exact=True).first
    def switch(tab):
        p.locator(f'[data-page="{tab}"]').click()
    def pick(key):
        p.locator('[data-arm]').select_option(key)
    def slider():
        return p.get_by_role('slider',name='回放时间')
    def size():
        w,overflow=p.evaluate('[innerWidth,document.documentElement.scrollWidth-innerWidth]')
        report['layouts'].append([w,overflow])
        check(overflow<=0,'horizontal overflow')
    try:
        with sync_playwright() as api:
            b=api.chromium.launch(headless=True,executable_path=str(CHROME))
            report['browser']=b.version
            ctx=b.new_context(viewport=dict(width=1440,height=900),locale='zh-CN',
                              accept_downloads=True,offline=True,service_workers='block')
            p=ctx.new_page()
            p.set_default_timeout(6500)
            p.on('console',console_message)
            p.on('pageerror',err)
            p.on('request',net)
            p.goto(file.resolve().as_uri())
            expect(p.locator('.verified')).to_be_visible(timeout=18000)
            check(p.url.startswith('file:///'),'not offline')
            mark('file_sha_decompress')
            size()
            shot('01-compare')
            arms=payload['arms']
            for key,a in arms.items():
                s=a['summary']
                p.locator(f'[data-choose="{key}"]').click()
                expect(p.locator('[data-arm]')).to_have_value(key)
                current=p.locator('.matrix tr.chosen')
                values=[int(f.replace(',','')) for f in current.locator('td').all_text_contents()[:4]]
                check(values==[s['shipped'],s['deadline']['S']['onTime'],s['snapshots'][2]['shipped'],s['trips']],
                      'matrix differs from sealed summary')
                button('到场起算').click()
                check(int(current.locator('td').nth(1).inner_text())==s['deadline']['A']['onTime'],'arrival anchor')
                button('扫描起算').click()
                report['arms'][key]=values
            pick('RETURN')
            with p.expect_download() as event:
                button('导出对照表').click()
            table=list(csv.reader(io.StringIO(event.value.path().read_text(encoding='utf-8-sig'))))
            check(len(table)==13 and all(x[1]==k and int(x[3])==1399 and x[-1]=='禁止'
                and [int(x[i]) for i in [4,6,7,8,9]]==[s['shipped'],s['deadline']['A']['onTime'],s['deadline']['S']['onTime'],
                    s['snapshots'][2]['shipped'],s['trips']] for x,(k,s) in zip(table[1:],
                ((k,a['summary']) for k,a in arms.items()),strict=True)), 'export mismatch')
            report['csvRows']=12
            mark('all_cases_dual_clock_csv')
            p.locator('.split details summary').first.click()
            expect(p.locator('.split .compact tbody tr')).to_have_count(8)
            switch('warehouse')
            r=arms['RETURN']
            first=next(o for o in r['orders'] if o['reentry'])
            expect(p.locator('[data-ticket]')).to_have_text(first['id'])
            check(int(slider().input_value())==first['zoneAt'],'initial clock')
            size()
            shot('02-store')
            for key in arms:
                pick(key)
                expect(p.locator('.bins button')).to_have_count(14)
                second=int(slider().input_value())
                active=sum(start<=second<end for _,_,start,end in arms[key]['stage'])
                check(active==p.locator('.bins .reserved').count(),'stage reservations')
                expect(p.locator('.rooms .room')).to_have_count(0 if key=='BASE' else 3)
            pick('RETURN')
            group=p.get_by_label('票类',exact=True)
            for tag,field in [('隔离','handed'),('时钟差','exit'),('自动托盘','exit'),('条件回线','zoneOut')]:
                group.select_option(tag)
                q=next(o for o in r['orders'] if o['id']==p.locator('[data-ticket]').inner_text())
                check(q[field] is not None,'ticket population')
                action={'隔离':'退接','条件回线':'回线'}.get(tag,'离场')
                p.locator('.marks').get_by_text(action,exact=True).click()
                expect(slider()).to_have_value(str(q[field]))
            button('设备动作').click()
            expect(p.locator('.route')).to_contain_text('复量重组')
            expect(p.locator('.route')).to_contain_text('回线交料')
            button('岗位与设备').click()
            expect(p.locator('.staff tbody tr')).to_have_count(len(r['byRole']))
            parked=next(t for t in r['trips'] if t['back']>t['check']+1)
            mid=(parked['back']+parked['check'])//2
            slider().evaluate("""(el,sec)=>{
                Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(el,sec)
                el.dispatchEvent(new Event('input',{bubbles:true}))
            }""",mid)
            expect(slider()).to_have_value(str(mid))
            got=p.locator('[data-held]').evaluate_all("rs=>Object.fromEntries(rs.map(x=>[x.dataset.role,Number(x.dataset.held)]))")
            check(got=={name:sum(asset.startswith(name+'.') and start<=mid<end for _,asset,start,end in r['locks'])
                   for name in r['byRole']},'held while waiting')
            spot=p.locator('[data-role="PARK"]')
            spot.locator('summary').click()
            expect(spot).to_contain_text('等待持有')
            mark('idle_but_leased_parking_all_roles')
            button('仓区状态').click()
            search=p.get_by_label('查找票号',exact=True)
            search.fill('missing')
            expect(p.get_by_role('status')).to_contain_text('没有匹配')
            button('清空筛选').click()
            search.fill(first['id'].lower())
            expect(p.locator('[data-ticket]')).to_have_text(first['id'])
            p.locator('.ticket .arrow').click()
            check(p.get_by_label('选择车次').locator('option:checked').inner_text().startswith(first['trip']),'ticket to trip')
            mark('admission_return_stage_filter_trace')
            button('双层样车').click()
            expect(p.locator('[data-arm]')).to_have_value('TIER')
            expect(p.locator('.ly-rig')).to_be_visible()
            button('安装层梁').click()
            expect(p.locator('[data-activity]')).to_have_text('安装层梁')
            t=next(tr for tr in arms['TIER']['trips'] if tr['decks'])
            n=t['decks'][0]
            check(str(n-1)==p.locator('.ly-rig-meter b').inner_text(),'beam before upper cargo')
            button('侧视').click()
            shot('03-beam')
            p.locator('.marks').get_by_text('末态',exact=True).click()
            check(str(t['unitCount'])==p.locator('.ly-rig-meter b').inner_text(),'loaded count')
            button('立体').click()
            shot('04-tier')
            button('隔板样车').click()
            expect(p.locator('[data-arm]')).to_have_value('MIX')
            button('安装隔板').click()
            expect(p.locator('[data-activity]')).to_have_text('安装隔板')
            button('俯视').click()
            button('末具落位').click()
            shot('05-mix')
            button('车等货样车').click()
            expect(p.locator('[data-arm]')).to_have_value('STRICT')
            button('门检').click()
            expect(p.locator('[data-activity]')).to_have_text('车等货')
            mark('upper_divider_vehicle_early')

            button('起点').click()
            old=int(slider().input_value())
            p.get_by_label('播放速度').select_option('0.1')
            expect(p.get_by_label('播放速度')).to_have_value('0.1')
            p.get_by_label('播放速度').select_option('60')
            button('播放记录').click()
            p.wait_for_function("value => Number(document.querySelector('input[type=range]').value)>value",arg=old)
            p.locator('.route button').nth(1).click()
            expect(button('播放记录')).to_be_visible()
            clicktime=slider().input_value()
            p.wait_for_timeout(240)
            check(clicktime==slider().input_value(),'pause at operation')
            button('末态').click()
            button('播放记录').click()
            expect(button('暂停回放')).to_be_visible()
            button('暂停回放').click()
            check(int(slider().input_value())<int(slider().get_attribute('max')),'restart from end')
            pick('RETURN')
            for key in arms:
                pick(key)
                a=arms[key]
                tr=a['trips'][int(p.get_by_label('选择车次').input_value())]
                expect(p.locator('.ly-rig-meter b')).to_have_text(str(len(tr['units'])))
                button('首具装入').click()
                expect(p.locator('.ly-rig-meter b')).to_have_text('0')
                p.locator('[data-unit]').last.click()
                expect(p.locator('.ly-rig-meter b')).to_have_text(str(len(tr['units'])))
            pick('RETURN')
            p.locator('.unit-info .arrow').click()
            expect(p.locator('[data-ticket]')).to_be_visible()
            mark('seek_speed_pause_restart_and_all_rigs')
            switch('ledger')
            quote=p.get_by_label('统一车费')
            expect(quote).to_have_value('')
            ceilings=p.locator('.economy .compact tbody tr').first.locator('td').all_text_contents()
            check(ceilings[:3]==['72','9','5'],'operational income ceilings')
            quote.fill('-1')
            expect(p.locator('.quotation')).to_contain_text('请输入')
            quote.fill('999.99')
            combined=r['summary']['commercial']['attached']
            for label,basis in [('合计运费','freightFen'),('净运费','netFreightFen')]:
                button(label).click()
                expect(p.locator('.quotation')).to_contain_text('0 / 234')
                estimate=combined[basis]-len(r['trips'])*99999
                check(str(abs(estimate))==re.sub(r'\D','',''.join(p.locator('.quotation b').all_text_contents()[-1:])),
                      'fee conversion')
            quote.fill('')
            button('合计运费').click()
            shot('06-economy')
            button('按车次').click()
            p.locator('.prices tbody button').first.click()
            expect(p.get_by_label('选择车次')).to_have_value('0')
            mark('quote_defaults_invalid_dual_estimate_links')
            for width in (1024,768,390,340):
                p.set_viewport_size({'width':width,'height':844})
                for key in ('compare','warehouse','truck','ledger'):
                    switch(key)
                    size()
                    if width==390:
                        shot('m-'+key)
            mark('responsive_viewports')
            check(not report['errors'] and not report['network'],'runtime / network')
            # Corrupt the digest on a disposable private copy. Do not touch the deliverable.
            bad=folder/'fixture_bad_digest.html'
            source=file.read_text(encoding='utf8')
            rewritten,n=re.subn('data-sha="[a-f0-9]{64}"','data-sha="'+'0'*64+'"',source)
            check(n==1,'digest marker')
            bad.write_text(rewritten,encoding='utf8')
            p.goto(bad.resolve().as_uri())
            expect(p.get_by_role('alert')).to_contain_text('未能载入仿真记录',timeout=15000)
            expect(p.locator('.matrix')).to_have_count(0)
            report['negative']='REJECTED'
            mark('corruption_rejected')
            b.close()
        check(report['errors']==report['network']==0,'network or error')
        report['status']='PASS'
        return report
    finally:
        dump(folder/'browser.json',report)


if __name__=='__main__':
    root,source,attempt=sys.argv[1:]
    check(re.fullmatch('[a-z0-9]+',root) and re.fullmatch('[a-z0-9]+',attempt),'preview id')
    _,priv,_=parent(source,'readback')
    preview=CONTROL/'preview'/root
    probe(preview/TITLE,preview/attempt,read(priv/'app-data.json'))
