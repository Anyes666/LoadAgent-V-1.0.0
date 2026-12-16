"""Offline LY-SVC edition. Follows linyi_operations.reader, with the exact supplement inventory checked."""
from html import escape
import re
from xml.etree import ElementTree
import bs4,markdown2
from .archive import OPS,check
from .appendices import SUPPLEMENTS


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
    expected = ['tables/'+stem+'.csv' for stem in SUPPLEMENTS]
    check([a.get('href') for a in tree.select('a')]==expected,'missing, repeated or reordered appendix')
    check(sorted(p.name for p in (base/'tables').iterdir())==sorted(s+'.csv' for s in SUPPLEMENTS),
          'appendix directory does not match')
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
<title>{escape(title)} · LoadAgent</title><style>{(OPS/'study.css').read_text(encoding='utf8')}</style>
</head><body id="top"><header><b><span class="mark"></span>Load<span>Agent</span></b><span class="scope">承运与结算　/　LY-SVC-1.0</span></header>
<div class="page"><nav aria-label="章节"><h2>章节索引</h2>{''.join(links)}<a class="back" href="#top">返回开头 ↑</a></nav>
<main><article>{parts}</article><footer>LoadAgent　·　临沂零担承运与结算研究　/　仅供本地研究
<a href="#top">返回开头 ↑</a></footer></main></div></body></html>"""
