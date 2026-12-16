"""Offline study reader. Package only synthetic figures and labelled aggregates."""
import argparse
import base64
from html import escape
from pathlib import Path
import re
import markdown2
from bs4 import BeautifulSoup
from .batch import ROOT, HERE, check, digest, read
from .records import REPORT, REFERENCE, TARGET, ACCEPT, copy_checked, COPIES, SELECTION

JS=r"""
const links=[...document.querySelectorAll('nav a')], steps=links.map(a=>document.querySelector(a.hash))
const sel=document.querySelector('select')
function active(){
  let current=0
  steps.forEach((n,i)=>{if(n.getBoundingClientRect().top<=150)current=i})
  if(window.innerHeight+window.scrollY>=document.documentElement.scrollHeight-4)current=steps.length-1
  links.forEach((a,i)=>{a.classList.toggle('live',i===current)
    if(i===current)a.setAttribute('aria-current','location')
    else a.removeAttribute('aria-current')
  })
  sel.selectedIndex=current
}
active()
window.addEventListener('scroll',active,{passive:true})
sel.addEventListener('change',()=>{location.hash=sel.value})
document.querySelector('#print').onclick=()=>print()
const dialog=document.querySelector('dialog'),pic=dialog.querySelector('img'),hint=dialog.querySelector('strong'),source=dialog.querySelector('#source')
for(const img of document.querySelectorAll('main img')){
  img.tabIndex=0;img.setAttribute('role','button');img.setAttribute('aria-label','放大 '+img.alt)
  img.onclick=()=>{
    pic.hidden=false;pic.style.display='block'
    pic.src=img.src;pic.alt=img.alt;hint.textContent=img.alt;source.hidden=true
    dialog.showModal()
  }
  img.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();img.click()}}
}
for(const a of document.querySelectorAll('a[data-ref]')){
  a.onclick=e=>{
    e.preventDefault()
    pic.style.display='none';hint.textContent='工作台内的证据路径'
    source.hidden=false;source.textContent=a.dataset.ref
    dialog.showModal()
  }
}
dialog.addEventListener('click',e=>{if(e.target===dialog)dialog.close()})
"""
BASE=REPORT/(TARGET+".md")


def text_file(file,s):
    with file.open("x",encoding="utf8",newline="\n") as f:
        f.write(s)


def convert(source,portable=False):
    doc=BeautifulSoup(markdown2.markdown(source,extras=["tables","fenced-code-blocks","cuddled-lists"]),"html.parser")
    check(doc.h1.text==TARGET and len(doc.select("h2"))==10 and len(doc.select("img"))==27,"paper structure")
    for a in doc.select("a"):
        path=(REPORT/a["href"]).resolve()
        check(path.is_relative_to(ROOT.resolve()) and path.is_file(),"invalid manuscript reference")
        if portable:
            a["href"]="#source"
            a["data-ref"]=path.relative_to(ROOT).as_posix()
            a["title"]="在工作台中定位证据"
    for img in doc.select("img"):
        path=(REFERENCE/img["src"]).resolve()
        check(path.is_relative_to((REFERENCE/"figures").resolve()) and path.is_file(),"illustration missing")
        mime={"png":"image/png","svg":"image/svg+xml"}[path.suffix[1:]]
        img["src"]="data:"+mime+";base64,"+base64.b64encode(path.read_bytes()).decode("ascii")
    for i,t in enumerate(doc.select("table")):
        size=len(t.find_all("th"))
        check(size>=2 and all(len(r.find_all("td"))==size for r in t.select("tbody tr")),"nonrectangular table")
        div=doc.new_tag("div",attrs={"class":"tbl","tabindex":"0","role":"region","aria-label":"表格 "+str(i+1)})
        if t.img:
            div["class"]="tbl gallery"
        elif size>=5:
            t["class"]="wide"
        for h in t.select('th'):
            h["scope"]="col"
        t.wrap(div)
    nav,opt=[],[]
    for i,h in enumerate(doc.select("h2")):
        h["id"]="sec"+str(i)
        name=escape(h.get_text(strip=True))
        nav.append(f'<a href="#sec{i}">{name}</a>')
        opt.append(f'<option value="#sec{i}">{name}</option>')
    stats=read(REFERENCE/"raw/verified_summary.json")["scenarios"]["BASE"]
    cover=[("全部入样",stats["orders"]),("模拟离场",stats["shipping"]["n"]),
           ("48 小时内离场",stats["timely"]),("留置未放行",stats["held"]["n"])]
    metrics=''.join(f'<div><span>{label} · 票</span><strong>{value:,}</strong></div>' for label,value in cover)
    doc.h1.find_next_sibling("p").insert_after(BeautifulSoup('<div class="numbers">'+metrics+'</div>',"html.parser"))
    css=(HERE/"reader.css").read_text(encoding="utf8")
    return f'''<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'">
    <title>{TARGET} · LoadAgent</title><style>{css}</style></head>
    <body><header><div class="bar"><span class="name">Load<b>Agent</b></span><span class="ed">研究报告　/　临沂零担物流</span>
    <select aria-label="跳至章节">{''.join(opt)}</select><button id="print">打印</button></div></header>
    <div class="layout"><aside><strong>目录</strong><nav aria-label="目录">{''.join(nav)}</nav>
    <p>图像可点击放大。横向滚动可查看完整表格。</p><p>LY-WH-1.0<br>仅供研究与复核</p></aside>
    <main>{doc}</main></div><dialog aria-label="查看细节"><form method="dialog"><strong></strong>
    <button autofocus>关闭</button></form><img alt=""><div id="source" hidden></div></dialog><script>{JS}</script></body></html>'''


def packed_markdown(text):
    refs=read(SELECTION)
    names={}
    for tag,files in COPIES.items():
        for f in files:
            names["artifacts/linyi_warehouse/"+refs[tag]+"/"+f]="../raw/"+tag+"_"+Path(f).name
    def translate(m):
        alt,ref=m.group(1),m.group(2)
        src=(REPORT/ref).resolve()
        if ref.startswith("figures/"):
            return "["+alt+"](../"+ref+")"
        k=src.relative_to(ROOT).as_posix()
        if k in names:
            dst=names[k]
        elif (REFERENCE/"inputs"/src.name).is_file():
            dst="../inputs/"+src.name
        elif src.is_relative_to(REFERENCE.resolve()):
            dst="../"+src.relative_to(REFERENCE).as_posix()
        else:
            return alt+"（工作台内 "+k+"）"
        return "["+alt+"]("+dst+")"
    result=re.sub(r'\[([^\]\n]+)\]\(([^)]+)\)',translate,text)
    for ref in re.findall(r'\]\(([^)]+)\)',result):
        target=(REFERENCE/"report"/ref).resolve()
        check(target.is_relative_to(REFERENCE.resolve()) and target.is_file(),"packed link "+ref)
    return result


def generate(out=None):
    text=BASE.read_text(encoding="utf8")
    preview=out is not None
    if preview:
        check(out.resolve().is_relative_to((ACCEPT/"check").resolve()),"outside preview")
        out.mkdir(parents=True,exist_ok=False)
    else:
        for ref in re.findall(r'!\[[^\]\n]+\]\(([^)]+)\)',text):
            check(ref.startswith("figures/"),"missing study figures")
            copy_checked(REFERENCE/ref,REPORT/ref)
        text_file(REFERENCE/"report/EXPERIMENT_REPORT.md",packed_markdown(text))
    local=(out or REPORT)/(TARGET+".html")
    portable=(out or REFERENCE/"report")/"研究报告.html"
    text_file(local,convert(text))
    text_file(portable,convert(text,True))
    print("reader",digest(local),"portable",digest(portable))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--preview",type=Path)
    generate(parser.parse_args().preview)
