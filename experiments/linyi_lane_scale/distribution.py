"""Exact-copy controls for the local research distribution and offline replay."""
from pathlib import Path,PureWindowsPath
from urllib.parse import unquote
from zipfile import ZipFile,ZIP_DEFLATED
import re
import shutil
import stat
from .archive import digest,check,secured,walk


def links(folder):
    docs=sorted(folder.glob("*.md"))
    check(len(docs)==4 and len(list((folder/"figures").glob("*.svg")))==4,"report set")
    paths=[]
    for f in docs:
        src=f.read_text("utf8")
        check("[TODO" not in src and "\ufffd" not in src and src.count("```")%2==0
              and src.count("$$")%2==0,"report formatting")
        for k in re.findall(r"!?\[[^\]]*\]\(([^)]+)\)",src):
            secured(folder,unquote(k.strip("<>")))
            paths.append(k)
    check(len(paths)>=14,"documentation links")
    return len(paths)


def validate_item(k):
    check(k and not any(x in k for x in ("\\",":","\0")) and not PureWindowsPath(k).drive
          and all(s not in ("",".","..") and s.rstrip(". ")==s and
                  not PureWindowsPath(s).is_reserved() for s in k.split("/")),"invalid archive name")


def create_zip(src,dst):
    with ZipFile(dst,"x",compression=ZIP_DEFLATED,compresslevel=6) as z:
        for p in sorted(src.rglob("*")):
            if p.is_file():
                k=p.relative_to(src).as_posix()
                validate_item(k)
                z.write(secured(src,k),k)


def extract(archive,dest,expected):
    check(not dest.exists() and expected,"new destination required")
    with ZipFile(archive) as z:
        members=z.infolist()
        names=set()
        for f in members:
            k=f.filename
            validate_item(k)
            mode=f.external_attr>>16
            check(k.casefold() not in names and k in expected and k==f.orig_filename
                  and not f.flag_bits&1 and not f.is_dir() and not stat.S_ISLNK(mode)
                  and (dest/k).resolve().is_relative_to(dest.resolve()),"zip member")
            names.add(k.casefold())
        check(len(names)==len(expected) and z.testzip() is None,"ZIP scope or CRC")
        dest.mkdir(parents=True)
        for f in members:
            out=dest/f.filename
            out.parent.mkdir(parents=True,exist_ok=True)
            with z.open(f) as a,out.open("xb") as b:
                shutil.copyfileobj(a,b,1024*1024)
            check(out.stat().st_size==f.file_size and digest(out)==expected[f.filename],"zip content")
    check(walk(dest)==expected,"directory mismatch")
    return len(names)
