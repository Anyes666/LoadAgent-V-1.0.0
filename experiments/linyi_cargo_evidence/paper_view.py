"""Compile a private offline reading copy of the Chinese report. No external assets."""
from __future__ import annotations

import base64
from hashlib import sha256
import html
from pathlib import Path

import markdown2
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[2]
DIR = ROOT / "docs/research/临沂货物适配_LY-CARGO-FIT-1.2"
INPUT = DIR / "临沂企业货物重构与自动化仓库适配研究.md"

CSS = """
:root{--navy:#133754;--mid:#476079;--teal:#096f6d;--ink:#1f3347;--hair:#d3e0e6;--ice:#eef5f6;
      --base:system-ui,"Microsoft YaHei UI","Microsoft YaHei","PingFang SC",sans-serif}
*{box-sizing:border-box}
body{margin:0;background:white;color:var(--ink);font:16px/1.94 var(--base);
     font-variant-numeric:tabular-nums;text-rendering:optimizeLegibility}
a{color:var(--teal);text-decoration:underline;text-underline-offset:4px;text-decoration-color:#87c1bc}
a:hover{color:#003a39;text-decoration-color:currentColor}
button,summary{font:inherit;color:var(--teal);cursor:pointer}
button{appearance:none;border:0;background:none}
:focus-visible{outline:3px solid #e1882a;outline-offset:4px}
::selection{color:#10283b;background:#c1ece7}
#top{position:relative}
.topbar{height:67px;border-top:5px solid var(--navy);border-bottom:1px solid var(--hair);color:var(--navy)}
.wrapper,.frame{max-width:1410px;margin:auto;padding-inline:clamp(19px,4.2vw,76px)}
.wrapper{display:flex;align-items:center;height:100%;justify-content:space-between;gap:12px}
.brand{font-weight:750;font-size:20px;letter-spacing:-.4px}
.brand i{font-style:normal;color:var(--teal)}
.series{font-size:13px;letter-spacing:.12em;padding-left:16px;border-left:1px solid #aec0ce;margin-left:16px}
.print{display:flex;gap:19px;align-items:center;font-size:14px;font-weight:600}
.print a{text-decoration:none}
.print button{padding:4px 12px;border:1px solid #93b3b7;border-radius:5px}
.frame{display:grid;grid-template-columns:minmax(196px,232px) minmax(0,1fr);gap:clamp(44px,5.3vw,83px);align-items:start}
aside{position:sticky;top:24px;padding-top:26px;max-height:calc(100vh - 34px);overflow:auto}
aside nav{font-size:14px;line-height:1.65}
.navhead{font-size:12px;letter-spacing:.1em;color:var(--mid);font-weight:650;padding:0 12px 14px}
aside a{min-height:42px;display:grid;grid-template-columns:24px 1fr;padding:9px 12px 9px 10px;color:#50667b;
        border-left:2px solid var(--hair);text-decoration:none}
aside a[aria-current]{border-color:var(--teal);background:var(--ice);color:#065f5e;font-weight:650}
aside a:hover{background:#f6f9fa}
aside a span{font:12px/23px Consolas,monospace;color:var(--teal)}
.endnav{margin:19px 5px 4px;display:block;border:0;font-size:13px;text-align:left}
article{min-width:0;padding:44px 0 70px;max-width:960px}
h1,h2,h3{font-weight:690;line-height:1.46;color:var(--navy);text-wrap:balance}
h1{font-size:clamp(27px,3.05vw,41px);line-height:1.38;margin:11px 0 11px;letter-spacing:.012em}
.subtitle{font-size:clamp(16px,1.5vw,19px);line-height:1.75;color:var(--mid);margin:0 0 22px}
.subtitle strong{font-weight:460;color:inherit}
.meta{font-size:13px;letter-spacing:.015em;line-height:1.75;color:#526c80;margin:0 0 26px;
display:flex;flex-wrap:wrap;gap:2px 12px}
.meta span{white-space:nowrap}
.meta span+span:before{content:"·";margin-right:12px;color:#68839e}
h4{font-size:17.5px;margin:1.65em 0 0;color:var(--teal);break-after:avoid}
@media(max-width:550px){.meta{display:grid;grid-template-columns:max-content max-content}.meta span:nth-child(3):before{content:none}}
.kicker{display:flex;align-items:center;gap:9px;color:var(--teal);font-weight:700;letter-spacing:.06em;font-size:13px}
.kicker:before{content:"";display:inline-block;background:var(--teal);width:24px;height:3px}
h2{font-size:25px;margin:2.4em 0 .72em;border-top:1px solid var(--hair);padding-top:22px}
h2:first-of-type{margin-top:35px}
h2 .num{font:600 .75em/1.6 Consolas,monospace;color:var(--teal);margin-right:13px}
h3{font-size:19.5px;margin:1.85em 0 .75em}
p,li{margin:.76em 0;overflow-wrap:break-word}
li::marker{font-weight:700;color:var(--teal)}
ol{padding-left:1.6em}
strong{color:var(--navy);font-weight:675}
blockquote{margin:24px 0 0;padding:15px 22px;border-left:3px solid var(--teal);background:#edf7f6;font-size:16px}
blockquote p{margin:0}
blockquote strong{color:#075e5c}
.tablewrap{margin:1.35em 0;max-width:100%;overflow-x:auto}
table{border-collapse:collapse;text-align:left;font-size:14px;line-height:1.64;width:100%;
      border-top:2px solid var(--navy);border-bottom:1.5px solid #59748d}
thead{color:var(--navy);background:#ecf2f6}
th,td{padding:9px 10px;border-bottom:1px solid #dce6eb;vertical-align:top}
th{font-weight:650}
tbody tr:nth-child(even){background:#f8fafb}
tbody tr:hover{background:#eef7f6}
tbody tr:last-child td{border-bottom:none}
td[style*=right]{white-space:nowrap}
tr td:first-child{color:var(--navy);font-weight:550}
figure{margin:32px 0 26px;max-width:100%;break-inside:avoid}
figure button{display:block;line-height:0;padding:0;width:100%;cursor:zoom-in;border:1px solid var(--hair)}
figure img{display:block;width:100%;height:auto}
figcaption{font-size:14px;color:var(--mid);line-height:1.65;margin-top:9px;text-align:center}
details.mobileonly{display:none}
dialog{padding:16px;max-width:98vw;max-height:98vh;overflow:auto;border:0;border-radius:7px}
dialog::backdrop{background:rgb(9 31 48 / .8)}
dialog img{display:block;max-height:82vh;max-width:93vw;width:auto}
dialog button{display:block;margin-left:auto;padding:3px 14px}
footer{padding-top:16px;margin-top:46px;border-top:1px solid var(--hair);color:var(--mid);font-size:13px}
@media(max-width:1090px){.frame{grid-template-columns:minmax(0,1fr);max-width:1000px}aside{display:none}
article{padding-top:28px}details.mobileonly{display:block;margin-top:20px;border-block:1px solid var(--hair);padding:8px 0}
details a{display:block;text-decoration:none;font-size:14px;line-height:1.6;padding:6px}
details a span{margin-right:8px;font-size:13px}.frame{gap:0}}
@media(max-width:710px){.series{display:none}.brand{font-size:18px}.topbar{height:58px}body{font-size:15.5px}
h2{font-size:22px}h3{font-size:18px}blockquote{padding:12px 16px;font-size:15px}
table{width:max-content;min-width:100%;max-width:720px;font-size:13px}
td,th{white-space:normal;padding:8px}article{padding-top:22px}.meta{font-size:12px}.print{gap:14px}
figure{margin:19px 0}figure button{min-height:44px}dialog img{width:1100px;max-width:none;max-height:none}
dialog button{position:sticky;top:0;left:0;margin:0;background:white;border:1px solid var(--hair)}}
@page{size:A4;margin:18mm 15mm 18mm}
@media print{.topbar,aside,details.mobileonly,dialog,footer{display:none!important}
.frame,article{display:block;padding:0;max-width:none}article{font-size:10.3pt;line-height:1.7}
body{print-color-adjust:exact;-webkit-print-color-adjust:exact}h1{font-size:20pt}h2{font-size:15pt;margin:17pt 0 9pt;padding-top:10pt}
h3{font-size:12pt;margin:13pt 0 5pt}h1,h2,h3,thead{break-after:avoid}
p,li{orphans:2;widows:2}blockquote,.subtitle{font-size:10.5pt}.meta{font-size:9pt}a{color:inherit;text-decoration:none}
.tablewrap{overflow:visible;margin:10pt 0}table{font-size:8.4pt;line-height:1.45;width:100%}
th,td{padding:4pt 4pt}tr,blockquote{break-inside:avoid}figure{margin:12pt 0}
figcaption{font-size:9pt}figure button{border:0}p,li{margin:5pt 0}thead{display:table-header-group}}
"""
SCRIPT = """
const nav = [...document.querySelectorAll('aside nav a')];
const sections = [...document.querySelectorAll('article h2')];
function update(){
  const active = sections.filter(h => h.getBoundingClientRect().top < 116).at(-1) || sections[0];
  for(const a of nav) {
    if (a.hash==='#'+active.id) a.setAttribute('aria-current','location');
    else a.removeAttribute('aria-current');
  }
}
let pending = false;
window.addEventListener('scroll',()=>{if (!pending) {pending=true;requestAnimationFrame(()=>{update();pending=false;});}}, {passive:true});
update();
document.querySelector('[data-print]').addEventListener('click',()=>window.print());
const pop=document.querySelector('dialog');
for (const a of document.querySelectorAll('figure button')) {
  a.addEventListener('click',()=>{
    const image=a.querySelector('img');
    const target=pop.querySelector('img');
    target.src=image.src;
    target.alt=image.alt;
    pop.showModal();
    pop.scrollTo(0,0);
  });
}
pop.querySelector('button').addEventListener('click',()=>pop.close());
pop.addEventListener('click',e=>{if(e.target===pop || e.target.tagName==='IMG')pop.close();});
for(const a of document.querySelectorAll('details a')) a.addEventListener('click',()=>{
  a.closest('details').open=false;
});
"""


def build():
    raw = INPUT.read_bytes()
    source = raw.decode("utf-8-sig")
    body = BeautifulSoup(markdown2.markdown(source, extras=["tables", "fenced-code-blocks"]), "html.parser")
    title = body.h1.get_text()
    body.h1.find_next("p")["class"] = "subtitle"
    meta = body.h1.find_next("p").find_next("p")
    meta["class"] = "meta"
    tags = meta.get_text().split("|")
    meta.clear()
    for tag in tags:
        cell = body.new_tag("span")
        cell.string = tag.strip()
        meta.append(cell)
    nav = []
    for index, heading in enumerate(body.select("h2"), 1):
        i, name = heading.get_text().split("　", 1)
        if int(i) != index:
            raise ValueError("section mismatch")
        heading["id"] = f"s{index}"
        number = body.new_tag("span", attrs={"class":"num"})
        number.string = f"{index:02}"
        heading.clear()
        heading.append(number)
        heading.append(name)
        nav.append(f'<a href="#s{index}"><span>{index:02}</span>{html.escape(name)}</a>')
    for i, table in enumerate(body.select("table"), 1):
        width = len(table.select("thead th"))
        if not width or any(len(row.select("td")) != width for row in table.select("tbody tr")):
            raise ValueError("ragged table " + str(i))
        for cell in table.select("th"):
            cell["scope"] = "col"
        table.wrap(body.new_tag("div", attrs={"class":"tablewrap","role":"region","tabindex":"0",
                                         "aria-label":f"表格 {i}，可横向滚动"}))
    for img in body.select("img"):
        src = (DIR/img["src"]).resolve()
        if not src.is_relative_to(DIR/"figures") or src.suffix != ".png":
            raise ValueError("unexpected illustration")
        wrapper = img.parent
        caption = wrapper.find_next_sibling("p")
        fig = body.new_tag("figure")
        title_btn = body.new_tag("button", attrs={"aria-label":"放大"+img["alt"]})
        img["src"] = "data:image/png;base64," + base64.b64encode(src.read_bytes()).decode()
        title_btn.append(img.extract())
        fig.append(title_btn)
        if not caption or not caption.find("em"):
            raise ValueError("missing caption")
        label = body.new_tag("figcaption")
        label.string = caption.get_text()
        fig.append(label)
        caption.decompose()
        wrapper.replace_with(fig)
    nav_html = "".join(nav)
    text = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)} · LoadAgent</title>
<meta name="source-sha256" content="{sha256(raw).hexdigest()}">
<meta name="referrer" content="no-referrer">
<style>{CSS}</style></head>
<body id="top"><header class="topbar"><div class="wrapper">
<div><span class="brand">Load<i>Agent</i></span><span class="series">仓配仿真研究</span></div>
<div class="print"><a href="{html.escape(INPUT.name)}">原始文档</a><button data-print>打印</button></div>
</div></header><div class="frame"><aside><div class="navhead">章节目录</div><nav aria-label="章节目录">{nav_html}</nav>
<a class="endnav" href="#top">↑　回到开头</a></aside>
<main><details class="mobileonly"><summary>章节目录</summary>{nav_html}</details><article>
<div class="kicker">研究报告　/　档案内部验证</div>{body}
<footer>LoadAgent　·　LY-CARGO-FIT-1.2　　图表已内嵌。源码和证据链接指向工作台本地文件。</footer>
</article></main></div>
<dialog aria-label="查看大图"><button>关闭大图　×</button><img alt=""></dialog>
<script>{SCRIPT}</script></body></html>"""
    target = INPUT.with_suffix(".html")
    target.write_text(text, encoding="utf-8")
    print(target.name, len(nav), len(body.select("figure")), len(body.select("table")))


if __name__ == "__main__":
    build()
