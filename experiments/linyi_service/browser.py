"""Test the exact local file in an isolated, offline Chrome context."""
from importlib.metadata import version
from pathlib import Path
import sys
import csv
from playwright.sync_api import sync_playwright,expect
from experiments.linyi_automation.browser_check import CHROME
from .archive import Run, CONTROL, ROOT, check, read, digest, dump, parent
from .preview import NAME


def verify(file,folder,book):
    check(file.resolve().is_relative_to(CONTROL.resolve()) and folder.resolve().is_relative_to(CONTROL.resolve()),
          'controlled test only')
    folder.mkdir(parents=True,exist_ok=False)
    report=dict(status='FAILED',file=digest(file),playwright=version('playwright'),network=0,
                screens={},tests=[],layouts=[],badChecksum='NOT_TESTED',warnings=0,errors=0)
    messages=[]
    def mark(label):
        print(label,flush=True);report['tests'].append(label)
    def message(msg):
        if msg.type in ('warning','error'):
            report[msg.type+'s']+=1
            messages.append(msg.text)
    def fault(error):
        report['errors']+=1;messages.append(str(error))
    def request(req):
        if req.url.split(':',1)[0] in ('http','https','ws','wss'):
            report['network']+=1
    def photo(label,full=False):
        target=folder/(label+'.png')
        page.screenshot(path=str(target),full_page=full,animations='disabled')
        report['screens'][target.name]=digest(target)
    try:
        with sync_playwright() as w:
            b=w.chromium.launch(headless=True,executable_path=str(CHROME))
            ctx=b.new_context(viewport={'width':1440,'height':900},offline=True,locale='zh-CN',service_workers='block',
                              accept_downloads=True)
            report['browser']=b.version
            page=ctx.new_page();page.set_default_timeout(8000)
            page.on('console',message);page.on('pageerror',fault);page.on('request',request)
            loc=page.locator
            def click(q):
                loc(q).first.click()
            def go(tab):
                click(f'[data-page="{tab}"]')
                loc(f'[data-current="{tab}"]').wait_for()
            def button(label):
                page.get_by_role('button',name=label,exact=True).first.click()
            def select(k):
                loc('[data-scenario]').select_option(k)
                loc(f'main[data-arm="{k}"]').wait_for()
            def width():
                a=page.evaluate('''()=>{
                  const root=document.documentElement;
                  return [innerWidth,root.scrollWidth-innerWidth,document.querySelector("main").dataset.current,
                   [...document.querySelectorAll("main *")].filter(el=>el.clientWidth>15&&el.scrollWidth>el.clientWidth+5
                     &&getComputedStyle(el).overflowX==="visible").map(el=>[el.tagName,el.className.toString().slice(0,30)])]
                }''')
                report['layouts'].append(a)
                check(a[1]<=0 and not a[3],'content overflow')
            def set_slider(selector,value):
                loc(selector).evaluate('''(el,value)=>{Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value").set.call(el,String(value));el.dispatchEvent(new Event("input",{bubbles:true}))}''',value)
            def get(sel,attribute):
                return loc(sel).first.get_attribute(attribute)
            def gridcount(zone):
                return int(get(f'[data-floor-zone="{zone}"]','data-count'))
            try:
                page.goto(file.as_uri())
                loc('[data-ready]').wait_for()
                main=book['arms']['CHECK']
                check(get('main','data-arm')=='CHECK' and loc('[data-case]').count()==8 and
                      loc('[data-qualified]').inner_text()=='0','overview')
                width();photo('01-总览',True)
                mark('Eight matched conditions and frozen overview')
                for k,arm in book['arms'].items():
                    click(f'[data-case="{k}"] button')
                    expect(loc('[data-scenario]')).to_have_value(k)
                    expect(loc('[data-gate="1"] b')).to_have_text(str(arm['summary']['shipped']))
                select('CHECK')
                go('cargo')
                filtered=loc('.cg-flows [data-flow]')
                check([int(b.locator('strong').inner_text().replace(',','')) for b in filtered.all()]==[348,387,82],
                      '817 risk and process paths')
                chosen=get('[data-cargo-detail]','data-cargo-detail')
                check(chosen and loc('[data-cargo-case]').count()==5 and loc('[data-cargo-unit]').count()==1,'sample')
                width();photo('02-货物分流',True)
                click('.cg-flows [data-flow="iso"]')
                check(get('[data-cargo-detail]','data-flow')=='iso' and loc('[data-cargo-trip]').count()==0,'isolation')
                click('.cg-flows [data-flow="iso"]')
                box=page.get_by_role('searchbox',name='搜索研究票键')
                box.fill('X999999')
                check(loc('[data-cargo-detail]').count()==0 and loc('.cg-empty').count()==1,'empty filter')
                box.fill('')
                for family in ('TOTE','SKID','LOOSE'):
                    page.get_by_label('装具或拒绝原因').select_option(family)
                    uid=get('[data-cargo-unit]','data-cargo-unit')
                    check(main['units'][uid]['carrier']==family,'family filter')
                    for act in ('GAUGE','BUILD','BIND','DOLLY','POSITION','PRESENT','LOAD'):
                        r=main['units'][uid]
                        expected=r['pieces'] if family=='LOOSE' and act in ('POSITION','PRESENT','LOAD') else 1
                        check(loc(f'[data-cargo-unit] [data-cargo-op="{act}"]').count()==expected,'missing handoff '+act)
                button('清空筛选')
                button('全日 1,399 票')
                for family in ('PALLET','BAG'):
                    page.get_by_label('装具或拒绝原因').select_option(family)
                    check(main['units'][get('[data-cargo-unit]','data-cargo-unit')]['carrier']==family,'old units')
                button('清空筛选')
                # Link a non-leading order to the correct vehicle and placement.
                v=next(t for t in main['trips'] if len(t['orders'])>=3)
                bid=v['orders'][1]
                box.fill(bid)
                click('[data-cargo-trip]')
                check(get('[data-truck]','data-truck')==v['id'] and get('[data-current-unit]','data-current-unit').startswith(bid+'.'),
                      'ticket to its unit')
                click('[data-trace]')
                check(get('[data-cargo-detail]','data-cargo-detail')==bid,'unit back to source')
                mark('817 cases, risk and no-result filters, five families, two-way order lookup')
                go('floor')
                check(gridcount('outside')==main['summary']['outsidePeak'],'outside peak')
                width();photo('03-仓内作业',True)
                click('[data-floor-jump="shortage"]')
                check(sum(int(k) for k in loc('[data-floor-stock]').evaluate_all('els=>els.map(e=>e.dataset.short)'))>0,
                      'inventory gap')
                click('[data-floor-zone="IN"]')
                check(loc('[data-floor-inspector="IN"] [role="meter"]').count()>=3,'three capacity dimensions')
                for t in (0,86400,172800,259200,main['last']):
                    set_slider('input[data-floor-seek]',t)
                    expect(loc('[data-floor-clock]')).to_have_attribute('data-floor-clock',str(t))
                    orders=main['orders']
                    def during(r,a,z):
                        return r[a] is not None and r[z] is not None and r[a]<=t<r[z]
                    check(gridcount('IN')==sum(during(o,'inAt','inOut') for o in orders)
                       and gridcount('stage')==sum(during(o,'reserved','ready') for o in orders)
                       and gridcount('FLOOR')==sum(during(o,'reserved','floorOut') for o in orders)
                       and gridcount('outside')==sum(during(o,'scan','inAt') for o in orders)
                       and gridcount('exit')==sum(v['exit']<=t for v in main['trips']),'time cut')
                    balances={k:0 for k in main['capacity']['stock']}
                    for row in main['stock']:
                        if row[0]<=t:
                            balances[row[1]]=row[3]
                    check(all(int(get(f'[data-floor-stock="{k}"]','data-balance'))==n for k,n in balances.items()),
                          'inventory balance')
                button('起点');click('[data-floor-play]')
                expect(loc('[data-floor-clock]')).not_to_have_attribute('data-floor-clock','0')
                click('[data-floor-play]')
                button('清场')
                check(gridcount('exit')==105 and not gridcount('FLOOR'),'clearance')
                click('[data-floor-zone="exit"]');click('[data-floor-owner]')
                check(loc('.lyf-selection').count()==1,'inspect operation')
                mark('Native cuts, four custody areas, replenishment, shortage and clock controls')
                go('truck')
                v,z=next((t,idx) for t in main['trips'] for idx,uid in enumerate(t['units'])
                     if main['units'][uid]['carrier']=='LOOSE' and main['units'][uid]['pieces']==3)
                loc('[data-trip-select]').select_option(v['id'])
                loc('[data-unit-select]').select_option(str(z))
                part=main['units'][v['units'][z]]
                check(loc('[data-box-select] option').count()==3,'three individual loose cases')
                loc('[data-box-select]').select_option('2')
                expect(loc('[data-current-box]')).to_have_attribute('data-current-box','2')
                click('[data-play-box]')
                expect(loc('[data-play]')).to_have_attribute('data-play','true')
                click('[data-play]')
                def cycles(uid):
                    unit=main['units'][uid]
                    return unit['pieces'] if unit['carrier']=='LOOSE' else 1
                c=sum(cycles(uid) for uid in v['units'][:z])
                loads=[o for o in main['ops'] if o[0]==v['id'] and o[1]=='LOAD'][c:c+3]
                for i,move in enumerate(loads):
                    stamp=20+i*part['articleMm'][2]
                    for ratio,lift in ((.27,part['liftMm']),(.71,0)):
                        set_slider('[data-truck-seek]',move[3]+int((move[4]-move[3])*ratio))
                        expect(loc('[data-current-box]')).to_have_attribute('data-current-box',str(i+1))
                        check(float(get('[data-fork-stage]','data-box-bottom-mm'))==stamp+lift
                               and int(get('[data-fork-stage]','data-base-mm'))==stamp
                               and get(f'[data-slot="{z}"]','data-boxes-loaded')==str(i),'box support')
                        if i==2 and lift:
                            check(loc('[data-support-box]').count()==2,'supporting boxes')
                            page.evaluate('scrollTo(0,0)');photo('07-逐箱进厢',True)
                    set_slider('[data-truck-seek]',move[4])
                    expect(loc(f'[data-slot="{z}"]')).to_have_attribute('data-boxes-loaded',str(i+1))
                set_slider('[data-truck-seek]',loads[0][3]+2)
                click('[data-trace]')
                check(loc('[data-cargo-unit] [data-cargo-op="LOAD"]').count()==3,'three cargo entries')
                mark('Loose cartons each have their own support, vertical entry, placement, withdrawal and return')
                go('truck')
                v=next(t for t in main['trips'] if t['id']=='V0038')
                loc('[data-trip-select]').select_option(v['id'])
                check(int(get('[data-loaded]','data-loaded'))==len(v['units']),'all positions')
                width();photo('04-整车',True)
                for key in ('top','side','space'):
                    click(f'[data-view="{key}"]')
                    check(get('[data-camera]','data-camera')==key,'camera selection')
                loc('[data-slot="1"]').focus()
                loc('[data-slot="1"]').press('Enter')
                check(get('[data-current-unit]','data-current-unit')==v['units'][1],'keyboard selection')
                loc('[data-unit-select]').select_option('0')
                for step in ('POSITION','PRESENT','LOAD','SECURE','EXIT'):
                    click(f'[data-op="{step}"]')
                    check(get('[data-step]','data-step')==step,'action selection')
                row=next(r for r in main['ops'] if r[0]==v['id'] and r[1]=='LOAD')
                for ratio,stage in ((.26,'纵向直进'),(.52,'垂直落放'),(.72,'叉具抽离'),(.88,'空载回位')):
                    set_slider('[data-truck-seek]',int(row[3]+ratio*(row[4]-row[3])))
                    expect(loc('[data-fork-stage]')).to_have_attribute('data-fork-stage',stage)
                    if stage=='纵向直进':
                        page.evaluate('scrollTo(0,0)');photo('05-承托进厢')
                click('[data-play-unit]')
                expect(loc('[data-play]')).to_have_attribute('data-play','true')
                click('[data-play]')
                click('[data-outlier]')
                check(get('[data-projection]','data-projection')=='outside','projection exception')
                loc('.sv-routes summary').click()
                check(loc('.sv-routes tbody tr').count()>0,'onward timing')
                click('[data-balance]')
                mark('Loaded slots, three projections, keyboard, support and release movement, failed projection')
                click('[data-example]')
                check(get('[data-account]','data-account')=='V0038' and
                      get('[data-payment]','data-payment')=='possible' and
                      get('[data-result-trips]','data-result-trips')=='1','low gross example')
                width();photo('06-结算区间',True)
                for amount,ok in [('4161.99','false'),('4162','true'),('4998.91','true'),('4998.92','false')]:
                    loc('[data-try-payment]').fill(amount)
                    expect(loc('[data-payment-pass]')).to_have_attribute('data-payment-pass',ok)
                click('[data-choice="B"]')
                click('[data-choice="group"]')
                check(loc('[data-basis]').count()==6,'service purchase')
                click('[data-price]');loc('[data-price]').fill('35.999')
                check(loc('input[data-price][aria-invalid=true]').count()==1,'malformed currency')
                click('[data-reset]')
                check(get('[data-payment]','data-payment')=='impossible','return to primary')
                click('[data-choice="group"]')
                check(loc('[data-basis="declared"] td').nth(1).inner_text()=='83' and
                      loc('[data-basis="floor"] td').nth(1).inner_text()=='0','purchase measures')
                mark('Both operators, two prices, integer cents, empty interval, external buyer exposure')
                with page.expect_download() as dl:
                    click('[data-export]')
                f=folder/'browser-export.csv';dl.value.save_as(str(f))
                with f.open(encoding='utf-8-sig',newline='') as src:
                    rr=list(csv.reader(src))
                check(len(rr)==106 and [row[1] for row in rr[1:]]==[v['id'] for v in main['trips']]
                    and all(len(z)==len(rr[0]) and z[6]=='7300.00' and z[-1]=='禁止' for z in rr[1:]),'csv export')
                for key,arm in book['arms'].items():
                    select(key)
                    check(int(get('[data-result-trips]','data-result-trips'))==0,'no dispatch baseline')
                    go('floor')
                    check(gridcount('outside')==arm['summary']['outsidePeak'],'arm floor identity')
                    go('truck');check(loc('[data-loaded]').count()==1,'arm layout')
                    go('cargo');check(loc('[data-cargo-case]').count()==5,'arm branch')
                    go('ledger')
                mark('CSV readback and eight arms linked across five views')
                select('CHECK')
                for px in (1440,1024,768,390,360):
                    page.set_viewport_size(dict(width=px,height=900))
                    for tab in ('overview','cargo','floor','truck','ledger'):
                        go(tab);width()
                        if px==390:
                            photo('窄屏-'+tab)
                mark('Five widths across five pages, intentional scroll only inside tables')
                check(not report['network'] and not report['errors'] and not report['warnings'],'console or outbound request')
                # Corrupt only the checksum in an isolated copy. The manuscript and delivery stay intact.
                text=file.read_text(encoding='utf8')
                check(text.count('data-sha="')==1,'checksum field')
                damaged=folder/'fault-injection-do-not-use.html'
                with damaged.open('x',encoding='utf8') as stream:
                    stream.write(text.replace('data-sha="','data-sha="ff',1))
                page.goto(damaged.as_uri())
                page.locator('[role="alert"]').wait_for()
                check(not loc('[data-ready]').count() and not report['network'],'failed open on corrupt file')
                report['badChecksum']='REJECTED'
                report['status']='PASS'
                mark('Checksum negative control fails closed')
            except Exception:
                photo('未通过时界面')
                raise
            finally:
                ctx.close();b.close()
    finally:
        dump(folder/'status.json',report)
        dump(folder/'messages.json',messages)
    return report


def main(preview):
    with Run('browser','browser '+preview,['browser.py','preview.py',ROOT/'experiments/linyi_automation/browser_check.py']) as t:
        _,v,m=t.source(preview,'preview',['site/'+NAME])
        _,r,_=t.source(m['review'],'review',['study.json'])
        t.m.update(preview=preview)
        t.note('local file workflow')
        report=verify(v/'site'/NAME,t.private/'browser',read(r/'study.json'))
        dump(t.out/'browser.json',report)
        t.note('browser verified')


if __name__=='__main__':
    main(*sys.argv[1:])
