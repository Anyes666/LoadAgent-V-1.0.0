"""Generate aggregate annexes from locked results. Review the MD against every cell."""
from pathlib import Path
from decimal import Decimal
from xml.etree import ElementTree
import re
from .archive import parent,read,digest,check,DOC
from .package import copyfile


def chart(table,summary):
    svg=['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 980 406" width="980" height="406" role="img">',
         '<title>连续到货三个窗口的收入与运力采购费下界比较</title>',
         '<rect width="980" height="406" rx="16" fill="#f4f8f9"/>',
         '<g font-family="Microsoft YaHei, Noto Sans CJK SC, sans-serif" fill="#15394b">',
         '<text x="32" y="40" font-size="22" font-weight="700">当前装具与采购假设下，收入无法覆盖运费</text>',
         '<text x="945" y="40" text-anchor="end" font-size="15">万元</text>']
    colors=["#007b70","#567aae","#ac5132"]
    for i,title in enumerate(["准入票净运费","准入票合计运费","单层运费下界"]):
        x=32+205*i
        svg.extend([f'<rect x="{x}" y="59" width="14" height="14" rx="3" fill="{colors[i]}"/>',
                    f'<text x="{x+23}" y="72" font-size="15">{title}</text>'])
    for i,d in enumerate([7,14,30]):
        a=table[str(d)]
        s=summary[f"{d}_B0"]["sums"]
        y=94+i*95
        svg.append(f'<text x="33" y="{y+43}" font-size="17" font-weight="600">{d} 天</text>')
        for k,n in enumerate([s["net_freight_proxy_fen"],s["declared_total_proxy_fen"],a["bounds_fen"]["padded"]]):
            w=n/1e6*1.13
            svg.append(f'<rect x="110" y="{y+23*k}" width="{w:.2f}" height="17" rx="2" fill="{colors[k]}"/>')
            svg.append(f'<text x="{119+w:.2f}" y="{y+23*k+14}" font-size="15">{n/1e6:,.2f}</text>')
    svg.append('<text x="32" y="386" font-size="14" fill="#506b77">仅比较已准入货物。下界放宽车源数和时钟限制，各组均未计入运输以外的支出。</text></g></svg>')
    raw="\n".join(svg)
    ElementTree.fromstring(raw)
    return raw


def validate_tables(report,summary,table):
    counts=[0,0]
    for row in report.splitlines():
        if not re.match(r"^\| (7|14|30) 天 \|",row):
            continue
        cells=[v.strip().replace(",","").replace("−","-") for v in row.strip("|").split("|")]
        d=cells[0].split()[0]
        if cells[1].startswith("B"):
            a=summary[d+"_"+cells[1]]
            values=[a["cut"]["departed"],a["sent"],a["punctual"],a["arrival48"],a["trips"],a["last"]/86400,
                    *[a["sums"][k]/1e6 for k in ["listed_cost_fen","contribution_fen","declared_contribution_fen"]]]
            counts[0]+=1
            actual=cells[2:]
        else:
            a=table[d]
            amount=a["amounts"]
            cost=a["bounds_fen"]["padded"]
            values=[a["sent"],amount["netFreightFen"]/1e6,amount["freightFen"]/1e6,cost/1e6,
                    (amount["freightFen"]-cost)/1e6]
            counts[1]+=1
            actual=cells[1:]
        check(all(abs(float(x)-v)<=.005001 for x,v in zip(actual,values,strict=True)),"MD numeric drift "+d+" "+cells[1])
    check(counts==[12,3],"report rows")


def annex(findings,review,browser):
    f,_,_=parent(findings,"findings")
    p,_,_=parent(review,"review")
    _,b,_=parent(browser,"browser")
    table,summary=read(f/"quantities.json"),read(p/"summary.json")["cases"]
    validate_tables((DOC/"综合验收报告.md").read_text(encoding="utf8"),summary,table)
    svg=chart(table,summary)
    path=DOC/"收入与运费下界.svg"
    if not path.exists():
        with path.open("x",encoding="utf8") as output:
            output.write(svg)
    check(path.read_text(encoding="utf8")==svg,"chart")
    for src,dst in [(b/"overview.png",DOC/"经营回放.png")]+[(v,DOC/v.name) for v in f.glob("*.csv")]:
        if not dst.exists():
            copyfile(src,dst)
        check(digest(src)==digest(dst),"annex mismatch")
    for md in DOC.glob("*.md"):
        for link in re.findall(r"\]\(([^)]+)\)",md.read_text(encoding="utf8")):
            check((DOC/link).resolve().exists(),"broken link "+link)
