"""Standalone financial view. No production entry or web server."""
import subprocess
from .archive import HERE,ROOT,UI,Run,read,dump,check,digest
from .tables import FILES as DEPS

TABLE="RUN_20261216_030136_tables"
TAGSHA="89f7acf8bdb0985bdcc5b68cd100d2972400afb8fd4d631648336dd6adf0bc7a"
NAME="临沂装载与运费核查.html"
FILES=DEPS+["web.py","bundle.mjs",ROOT/"package.json",ROOT/"package-lock.json",ROOT/"tsconfig.json"]


def feed(r):
    r.seal(TABLE,TAGSHA)
    src=r.get(TABLE,"feed.json","tables")
    check(digest(src)==read(r.get(TABLE,"tablebook.json","tables"))["feed"],"invalid input digest")
    return src


def build():
    with Run("site","web",[*FILES,*UI.glob("*.*")],tables=TABLE) as r:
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
