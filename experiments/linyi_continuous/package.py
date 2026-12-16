"""Deliver controlled local copies only. Never put an ALP, trace, raw key or HTML in Git."""
import sys
from pathlib import Path
import shutil
import zipfile
import hashlib
from .archive import Run, STUDY, HERE, parent, read, check, dump, digest, walk
from . import web, tables


def copyfile(source,dest):
    dest.parent.mkdir(parents=True,exist_ok=True)
    with source.open("rb") as f,dest.open("xb") as g:
        shutil.copyfileobj(f,g)
    check(digest(source)==digest(dest),"local copy")


def make(browser):
    accepted=read(STUDY/"raw/rerun.json")
    data,windows,review=accepted["inputs"],accepted["native"],accepted["review"]
    with Run("package","package "+browser,["package.py","tables.py","browser.py","web.py","resume.py"],
             browser=browser,**accepted) as r:
        r.note("Verify four-way linkage")
        target=r.private/"交付"
        table_dir=target/"统一实验数据集"
        p,b,meta=r.source(browser,"browser",["browser.json"])
        status=read(p/"browser.json")
        check(status["status"]=="PASS" and status["review"]==review,"review identity")
        _,website,site=r.source(status["site"],"site",["交付/"+web.NAME])
        check(status["sha256"]==digest(website/"交付"/web.NAME),"reviewed entry")
        copyfile(website/"交付"/web.NAME,target/web.NAME)
        source,private,source_record=r.source(data,"inputs",["orders.json","model.json","templates.json","pieces.json",
                "row_index.json","parameters.json","road_posthoc.json","vehicles.json","support.json","economics.json",
                "dataset.json","history.json","lineage.json",tables.TAIL])
        r.note("Join templates, pieces, vehicles, streams and generate field dictionary")
        counts=tables.export(private,source,table_dir)
        for name in ["orders","model","templates","pieces","parameters","road_posthoc"]:
            copyfile(private/(name+".json"),table_dir/"原生输入"/(name+".json"))
        for name in ["vehicles","support","economics","dataset","lineage"]:
            copyfile(source/(name+".json"),table_dir/"参数与口径"/(name+".json"))
        reviewed,v,review_record=r.source(review,"review",["summary.json","scale.json"])
        s=read(reviewed/"summary.json")
        check(s["experiments"]==windows and review_record["inputs"][data]["sha256"]==r.m["data_hash"][data],"inputs")
        r.note("Attach the exact projects, synchronized accounting and coordinates")
        for name in windows:
            pub,folder,record=r.source(name,"native",["engine.json"])
            engine=read(pub/"engine.json")
            check(review_record["inputs"][name]["sha256"]==r.m["data_hash"][name],"native identity")
            path=engine["model"]
            copyfile(r.pin(name+"/model",folder/path,record["private_hashes"][path]),
                     target/"AnyLogic"/(str(engine["days"])+"天")/Path(path).name)
        for key in s["cases"]:
            for suffix in ["orders","trips"]:
                file=key+"_"+suffix+".json"
                copyfile(r.pin(file,v/file,review_record["private_hashes"][file]),table_dir/"逐票逐车"/file)
        copyfile(reviewed/"summary.json",table_dir/"参数与口径/结果.json")
        copyfile(reviewed/"scale.json",table_dir/"参数与口径/单日诊断.json")
        r.note("Re-read every file from the dataset archive")
        manifest=walk(table_dir)
        dump(table_dir/"SHA256.json",manifest)
        zipped=target/"统一实验数据集.zip"
        with zipfile.ZipFile(zipped,"x",zipfile.ZIP_DEFLATED,compresslevel=5) as z:
            for f in sorted(table_dir.rglob("*")):
                if f.is_file():
                    z.write(f,f.relative_to(target).as_posix())
        with zipfile.ZipFile(zipped) as z:
            check(len(z.infolist())==len(manifest)+1,"zip count")
            for k,h in {**manifest,"SHA256.json":digest(table_dir/"SHA256.json")}.items():
                check(hashlib.sha256(z.read(table_dir.name+"/"+k)).hexdigest()==h,"zip entry")
        receipt=dict(web=digest(target/web.NAME),dataset=digest(zipped),size=zipped.stat().st_size,
                     entries=len(manifest)+1,counts=counts,browser=browser,**accepted)
        dump(r.out/"receipt.json",receipt)
        print(counts,flush=True)
        (target/"先读我.md").write_text("""# 临沂连续经营基准 LY-CONT-1.0

- 双击临沂连续经营基准.html。使用近期 Chrome 或 Edge，首次解压需数秒。默认 30 天 B3，点击含清场可查看最后状态，点击最近叫车进入发车台账。逐票追溯可切换首日原未发票和本次单票筛出的 5 票。
- AnyLogic 目录分三窗。用 8.9.10 个人学习版打开一个 LinyiWarehouseDES.alp，选择 Audit 全速运行或 Simulation 动态观察。工程名相同，每窗使用独立可写工作区。重新运行请先复制工程到独立目录。仿真结束后关闭该实例再开另一个。没有必要同时运行。
- 统一实验数据集目录与同名压缩包内容一致。先看使用说明和字段字典。逐票逐车中每个需求窗与规则都有独立订单账和车账，装入动作含时钟及位置，编号从零开始。页面车次从一开始，对应车账 id 加一。
- 仅供本地研究。企业实测缺口、假设与已列成本详见工作台 docs/research/临沂连续经营基准_LY-CONT-1.0。经营未通过，禁止据此放行。请保留交付原件及哈希，避免向外传输明细。
""",encoding="utf-8")


if __name__=="__main__":
    make(sys.argv[1])
