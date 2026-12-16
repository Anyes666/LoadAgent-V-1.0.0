"""Build the local, no-script edition of the article and inspect the actual page."""
from html import escape
import re
from xml.etree import ElementTree
import bs4,markdown2
from .archive import HERE,check


def html(text,base):
    title=text.splitlines()[0].removeprefix('# ').strip()
    fragment=markdown2.markdown(text,extras=['tables'])
    tree=bs4.BeautifulSoup(fragment,'html.parser')
    check(len(tree.find_all('h1'))==1 and len(tree.find_all('h2'))==9,'chapter anchors')
    strap=tree.h1.find_next_sibling('p')
    dates=strap.get_text().split('　')
    check(len(dates)==4 and dates[2]=='｜','masthead dates')
    strap.clear()
    for i in (0,1,3):
        tag=tree.new_tag('strong' if not i else 'span')
        tag.string=dates[i]
        strap.append(tag)
    links=[]
    for i,h in enumerate(tree.select('h2')):
        h['id']='sec'+str(i)
        links.append(f'<a href="#sec{i}">{escape(h.get_text(strip=True))}</a>')
    for i,img in enumerate(tree.find_all('img'),1):
        rel=img['src']
        path=(base/rel).resolve()
        check(path.is_file() and path.is_relative_to(base.resolve()) and path.suffix=='.svg','broken figure')
        svg=path.read_text(encoding='utf-8')
        ElementTree.fromstring(svg)
        svg=svg.replace('id="cap"',f'id="cap{i}"').replace('url(#cap)',f'url(#cap{i})')
        fig=tree.new_tag('figure')
        graph=tree.new_tag('div',attrs={'class':'graph','tabindex':'0','aria-label':img['alt']})
        fig.append(graph)
        graph.append(bs4.BeautifulSoup(svg,'html.parser').svg)
        # HTML parser lower-cases SVG attributes, and the HTML5 tree builder
        # restores mixed case in the SVG namespace. Normalize serialized markup too.
        p=img.parent
        caption=p.find_next_sibling('p')
        check(caption and caption.get_text().strip().startswith('图 '+str(i)), 'missing caption')
        caption.name='figcaption'
        fig.append(caption.extract())
        p.replace_with(fig)
    for i,tab in enumerate(tree.find_all('table'),1):
        wrap=tree.new_tag('div',attrs={'tabindex':'0','class':'data','aria-label':f'数据表 {i}'})
        tab.wrap(wrap)
        heads=tab.find_all('th')
        check(len(heads)>1 and tab.tbody is not None,'empty table')
        for h in heads:
            h['scope']='col'
        if any(h.get('style','').replace(' ','').startswith('text-align:right') for h in heads):
            tab['class']='numbers'
        for tr in tab.tbody.find_all('tr'):
            check(len(tr.find_all('td'))==len(heads),'ragged table '+str(i))
    check(len(tree.select('.graph'))==6 and len(tree.select('.data'))>=15,'figures and tables')
    check(len(tree.select('a'))==8,'appendix count')
    for item in tree.select('a'):
        target=(base/item['href']).resolve()
        check(target.is_relative_to(base.resolve()) and target.suffix=='.csv' and target.is_file(),'table link')
        item['download']=''
    parts=str(tree)
    for key in ['viewBox','markerUnits','markerWidth','markerHeight','refX','refY']:
        parts=parts.replace(key.lower()+'=',key+'=')
    check(not any(token in parts for token in ('[[','**','<script','�')),'unfinished markup')
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:">
<title>{escape(title)} · LoadAgent</title><style>{(HERE/'study.css').read_text(encoding='utf8')}</style>
</head><body id="top"><header><b><span class="mark"></span>Load<span>Agent</span></b><span class="scope">仓运研究　/　LY-OPS-1.0</span></header>
<div class="page"><nav aria-label="章节"><h2>章节索引</h2>{''.join(links)}<a class="back" href="#top">返回开头 ↑</a></nav>
<main><article>{parts}</article><footer>LoadAgent　·　临沂零担仓运研究　/　仅供本地研究　
<a href="#top">返回开头 ↑</a></footer></main></div></body></html>"""


def inspect(path, folder):
    from playwright.sync_api import sync_playwright
    from experiments.linyi_automation.browser_check import CHROME
    folder.mkdir(parents=True,exist_ok=True)
    errors=[]
    layouts={}
    with sync_playwright() as playwright:
        browser=playwright.chromium.launch(executable_path=str(CHROME),headless=True)
        try:
            page=browser.new_page(viewport={'width':1440,'height':1060},offline=True)
            page.on('pageerror',lambda e:errors.append(str(e)))
            page.on('console',lambda m:errors.append(m.text[:100]) if m.type in ('error','warning') else None)
            page.on('request',lambda r:errors.append('unexpected resource') if r.url!=path.resolve().as_uri() else None)
            page.goto(path.resolve().as_uri(),wait_until='load',timeout=30000)
            page.evaluate('document.fonts.ready')
            for width in (1440,1024,768,390,340):
                page.set_viewport_size({'width':width,'height':1050 if width>=768 else 844})
                status=page.evaluate("""() => ({
                    overflow:document.documentElement.scrollWidth-window.innerWidth,
                    graphics:document.querySelectorAll('svg[role=img]').length,
                    tables:document.querySelectorAll('table').length,
                    wide:[...document.querySelectorAll('.data, .graph')].filter(el=>el.scrollWidth>el.clientWidth+2).length,
                    badAnchors:[...document.querySelectorAll('a[href^="#"]')].some(el=>!document.querySelector(el.hash)),
                    overlaps:[...document.querySelectorAll('svg')].flatMap((svg,index)=>{
                      const hits=[], ls=[...svg.querySelectorAll('text')].map(t=>[t.getBBox(),t.textContent]);
                      const {width:w,height:h}=svg.viewBox.baseVal;
                      for (const [i,[b,label]] of ls.entries()) {
                        if(b.x<0||b.x+b.width>w||b.y<0||b.y+b.height>h)hits.push([index,label]);
                        for(const [c,other] of ls.slice(0,i)) {
                          const dx=Math.min(b.x+b.width,c.x+c.width)-Math.max(b.x,c.x);
                          const dy=Math.min(b.y+b.height,c.y+c.height)-Math.max(b.y,c.y);
                          if(dx>2 && dy>3)hits.push([index,label,other]);
                        }
                      }
                      return hits
                    })
                })""")
                layouts[str(width)]=status
                if width in (1440,390):
                    page.screenshot(path=str(folder/f'page-{width}.png'))
                if width==1440:
                    for i,g in enumerate(page.locator('figure .graph').all(),1):
                        g.screenshot(path=str(folder/f'graph-{i}.png'))
                    page.evaluate('window.scrollTo(0,0)')
            page.set_viewport_size({'width':1440,'height':900})
            page.locator('nav a[href="#sec6"]').click()
            check(page.url.endswith('#sec6') and page.locator('#sec6').bounding_box()['y']<150,'jump to income')
            page.locator('nav .back').click()
            check(page.evaluate('window.scrollY')==0,'jump to title')
            result=dict(browser=browser.version,markdown=markdown2.__version__,bs4=bs4.__version__,
                        errors=errors,layouts=layouts,offline=True,script=False)
        finally:
            browser.close()
    return result


def validate(result):
    check(not result['errors'],'offline reader console or network '+str(result['errors'])[:210])
    for width,r in result['layouts'].items():
        check(r['overflow']<=0 and not r['badAnchors'] and r['graphics']==6 and
              r['tables']>=15 and not r['overlaps'] and (width!='1440' or not r['wide']),
              'layout '+width+' '+str(r)[:390])
