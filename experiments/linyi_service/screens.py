"""Inspect one locally built preview on desktop and mobile. No services or remote requests."""
from playwright.sync_api import sync_playwright
from experiments.linyi_automation.browser_check import CHROME
from .archive import Run,check,dump,read,ROOT
from .preview import NAME
import sys


def main(name):
    with Run('screens','screens '+name,['screens.py','preview.py',ROOT/'experiments/linyi_automation/browser_check.py']) as t:
        _,source,_=t.source(name,'preview',['site/'+NAME])
        t.m.update(preview=name)
        r=[];errors=[]
        with sync_playwright() as w:
            b=w.chromium.launch(headless=True,executable_path=str(CHROME))
            p=b.new_page(viewport={'width':1440,'height':900},offline=True,locale='zh-CN',service_workers='block')
            p.set_default_timeout(9000)
            p.on('pageerror',lambda error:errors.append(str(error)))
            p.on('console',lambda m:errors.append(m.text) if m.type=='error' else None)
            p.goto((source/'site'/NAME).as_uri())
            try:
                p.wait_for_selector('[data-ready]')
                for width in [1440,390,360,768,1024]:
                    p.set_viewport_size(dict(width=width,height=900))
                    for tab in ['overview','cargo','floor','truck','ledger']:
                        p.locator('[data-page="'+tab+'"]').click()
                        p.wait_for_selector('[data-current="'+tab+'"]')
                        p.evaluate('scrollTo(0,0)')
                        metrics=p.evaluate('''()=>{
                          const w=innerWidth;
                          return [document.documentElement.scrollWidth-w,document.body.scrollHeight,
                           [...document.querySelectorAll("main *")].filter(el=>el.clientWidth>15&&el.scrollWidth-el.clientWidth>5&&
                               ["visible"].includes(getComputedStyle(el).overflowX)).slice(0,10).map(el=>[el.tagName,el.className.toString().slice(0,45),el.scrollWidth-el.clientWidth])]
                        }''')
                        r.append([width,tab,*metrics])
                        if width in (1440,390):
                            p.screenshot(path=str(t.private/f'{width}_{tab}.png'),animations='disabled')
            finally:
                dump(t.private/'errors.json',errors)
                dump(t.out/'sizes.json',r)
                b.close()
        check(not errors,'browser error')
        t.note('screens retained')


if __name__=='__main__':
    main(*sys.argv[1:])
