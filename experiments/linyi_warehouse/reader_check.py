"""Review the actual local reader, portable copy, embedded images, tables and print layout."""
import re
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
from experiments.linyi_automation.browser_check import CHROME
from .batch import ROOT, check, read, dump, digest
from .records import REFERENCE, ACCEPT, REPORT, TARGET
from .reader import BASE


def run(logs,shots):
    shots.mkdir(exist_ok=False,parents=True)
    counters={"figures":27,"tables":26,"references":24,"sections":10}
    bad=[]
    pdf_bytes=0
    resolved={}
    for label,anchor in (("article",BASE),("package",REFERENCE/"report/EXPERIMENT_REPORT.md")):
        paths=re.findall(r'\]\(([^)]+)\)',anchor.read_text(encoding="utf8"))
        for f in paths:
            file=(anchor.parent/f).resolve()
            check(file.is_file() and file.is_relative_to(ROOT if label=="article" else REFERENCE),label+" missing "+f)
        resolved[label]=len(paths)
    refs=read(REFERENCE/"inputs/release_inputs.json")
    check(refs["browser"] in BASE.read_text(encoding="utf8"),"old browser evidence")
    documents=[REPORT/(TARGET+".html"), REFERENCE/"report/研究报告.html"]
    sizes=[(1500,960),(1280,800),(820,950),(390,844),(320,720)]
    with sync_playwright() as p:
        browser=p.chromium.launch(executable_path=str(CHROME),headless=True)
        for port,doc in enumerate(documents):
            page=browser.new_page(viewport={"width":1500,"height":960},offline=True,reduced_motion="reduce")
            page.on("pageerror",lambda e:bad.append(str(e)[:100]))
            page.on("request",lambda r:bad.append("network") if r.url.startswith(("http:","https:")) else None)
            page.on("console",lambda m:bad.append(m.text[:100]) if m.type=="error" else None)
            page.goto(doc.as_uri())
            for selector,key in (("main img","figures"),("main a","references"),("main table","tables"),("main h2","sections")):
                check(page.locator(selector).count()==counters[key],"reader structure "+key)
            check(page.locator("main img").evaluate_all("t=>t.every(e=>e.complete&&e.naturalWidth>=900)"),"broken figure")
            for w,h in sizes:
                page.set_viewport_size({"width":w,"height":h})
                page.evaluate("scrollTo(0,0)")
                check(page.evaluate("document.body.scrollWidth<=innerWidth+1"),"unexpected body overflow")
                if not port:
                    page.screenshot(path=str(shots/("viewport_"+str(w)+".png")))
                if w>=1100:
                    page.locator("nav a").nth(3).click()
                else:
                    page.locator("select").select_option("#sec3")
                check(page.evaluate("location.hash")== "#sec3","section jump")
            img=page.locator('img[alt="货叉起升"]')
            img.press("Enter")
            expect(page.locator("dialog")).to_be_visible()
            expect(page.locator("dialog img")).to_be_visible()
            page.keyboard.press("Escape")
            expect(page.locator("dialog")).to_be_hidden()
            if port:
                page.locator("main a").first.click()
                expect(page.locator("#source")).to_contain_text("linyi_warehouse")
                page.keyboard.press("Escape")
            else:
                page.set_viewport_size({"width":1450,"height":940})
                page.locator(".gallery").nth(2).evaluate("p=>p.scrollIntoView({block:'center'})")
                page.screenshot(path=str(shots/"装车接力.png"))
                page.emulate_media(media="print")
                check(page.locator("header").is_hidden(),"print chrome")
                output=page.pdf(path=str(shots/"print_preview.pdf"),print_background=True,prefer_css_page_size=True)
                pdf_bytes=len(output)
                check(pdf_bytes>300000,"missing PDF content")
            page.close()
        browser.close()
    check(not bad,"document browser "+str(bad[:1]))
    dump(logs,dict(status="PASS",evidence=resolved,pages=2,checksPerPage=counters,printBytes=pdf_bytes,
                 sha256=[digest(f) for f in documents],dimensions=sizes,consoleErrorsAndNetwork=bad,zoom="Enter and Escape"))
    print(counters,resolved,pdf_bytes)


if __name__=="__main__":
    run(REFERENCE/"logs/reader.json",ACCEPT/"check/reader_review")
