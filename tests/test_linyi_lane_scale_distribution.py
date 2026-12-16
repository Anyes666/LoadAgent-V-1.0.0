"""Malformed paths, duplicate entries, receipts, HTML and isolated extraction."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile,ZipInfo
import base64
import gzip
import json
import stat

from experiments.linyi_lane_scale.distribution import create_zip,extract,validate_item
from experiments.linyi_lane_scale.archive import walk,dump
from experiments.linyi_lane_scale.verify_release import audit,equal,embedded,unique


class ReleaseFiles(TestCase):
    def setUp(self):
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base=Path(folder.name)
        self.input=self.base/"input"
        self.input.mkdir()
        dump(self.input/"小例.json",dict(test=1))
        dump(self.input/"sha256.json",walk(self.input))
        self.src=self.base/"sample.zip"
        self.dst=self.base/"extract"

    def test_ok(self):
        create_zip(self.input,self.src)
        self.assertEqual(extract(self.src,self.dst,walk(self.input)),2)
        self.assertEqual(audit(self.input),audit(self.dst))
        with self.assertRaises(ValueError):
            extract(self.src,self.dst,walk(self.input))
        with self.assertRaises(FileExistsError):
            create_zip(self.input,self.src)

    def test_paths(self):
        for name in ("X:/a","../file","a/../../b","/absolute","c:relative","nul.txt",
                     "\\\\server\\item","a//b","a. /b","a/b:stream","a/./b"):
            with self.subTest(name=name),self.assertRaises(ValueError):
                validate_item(name)

    def test_duplicate(self):
        with ZipFile(self.src,"x") as f:
            f.writestr("A",b"foo")
            f.writestr("a",b"foo")
        with self.assertRaises(ValueError):
            extract(self.src,self.dst,{"A":0,"a":0})
        self.assertFalse(self.dst.exists())

    def test_symlink(self):
        with ZipFile(self.src,"x") as f:
            a=ZipInfo("link")
            a.create_system=3
            a.external_attr=stat.S_IFLNK<<16
            f.writestr(a,b"elsewhere")
        with self.assertRaises(ValueError):
            extract(self.src,self.dst,{"link":0})
        self.assertFalse(self.dst.exists())

    def test_corrupt(self):
        create_zip(self.input,self.src)
        with self.assertRaises(ValueError):
            extract(self.src,self.dst,{"小例.json":"bad"})
        bad=walk(self.input)
        bad["小例.json"]="0"*64
        with self.assertRaises(ValueError):
            extract(self.src,self.dst,bad)

    def test_drift(self):
        path=self.input/"小例.json"
        path.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            audit(self.input)
        path.rename(self.input/"missing.json")
        with self.assertRaises(ValueError):
            audit(self.input)

    def test_semantics(self):
        with self.assertRaises(ValueError):
            unique([("name",False),("name",True)])
        with self.assertRaises(ValueError):
            equal({"x":1},{"x":True},"type")
        equal({"y":0,"z":[1]},{"z":[1],"y":0},"reordering")

    def test_embedded(self):
        path=self.base/"tiny.html"
        raw=json.dumps({"n":4}).encode()
        h=sha256(raw).hexdigest()
        body=base64.b64encode(gzip.compress(raw)).decode()
        markup=f'<script id="bundle" type="application/octet-stream" data-sha="{h}">{body}</script>'
        path.write_text(markup,encoding="utf8")
        self.assertEqual(embedded(path),({"n":4},h))
        for body in (markup*2,markup.replace(h,"e"*64),""):
            path.write_text(body,encoding="utf8")
            with self.assertRaises(ValueError):
                embedded(path)
