"""Standalone financial view. No production entry or web server."""
import subprocess
from .archive import HERE,ROOT,UI,Run,read,dump,check,digest
from .exports import dependency,upstream

TB="RUN_20261216_102239_tables"
T_SHA="5a4e1b23aeca3c359830655ee065493964e2cf22052401d92438c6d652d71e36"
NAME="临沂自主组车核查.html"
FILES=[ROOT/"package.json",ROOT/"package-lock.json",ROOT/"tsconfig.json",*UI.glob("*.*")]


def feed(r):
    dependency(r)
    upstream(r,TB,T_SHA,"tables",["exports.py","tables.py"])
    src=r.get(TB,"feed.json","tables")
    check(digest(src)==read(r.get(TB,"tablebook.json"))["feed"],"invalid input digest")
    return src


def build():
    with Run("site","web",FILES,tables=TB) as r:
        src=feed(r)
        ts=["node",str(ROOT/"node_modules/typescript/bin/tsc"),"--noEmit","--pretty","false"]
        cmds={"component":[*ts,"--ignoreConfig","--jsx","react-jsx","--target","ES2022","--module","ESNext",
                 "--moduleResolution","bundler","--lib","ES2022,DOM","--strict","--skipLibCheck",
                 str(UI/"main.tsx"),str(UI/"ambient.d.ts")],
              "workspace":ts,
              "build":["node",str(HERE/"bundle.mjs"),str(src),str(r.private/"交付")]}
        for label,cmd in cmds.items():
            r.note(label)
            with (r.private/(label+".log")).open("xb") as log:
                subprocess.run(cmd,cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,timeout=240,check=True)
        proof=read(r.private/"交付/build.json")
        check(digest(r.private/"交付"/NAME)==proof["sha256"] and digest(src)==proof["payload"],"stale view")
        dump(r.out/"build.json",dict(**proof,types="PASS",workspace="PASS"))


if __name__=="__main__":
    build()
