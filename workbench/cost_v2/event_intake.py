"""Immutable event intake index owned by one isolated COST_V2 run."""
from hashlib import sha256
from pathlib import Path
from contextlib import closing
import json
import sqlite3

from src.loadagent.domain.inventory import timestamp


class EventIntake:
    def __init__(self, path, *, events=None):
        self.path=Path(path)
        if events is not None:
            with self.path.open('xb'):
                pass
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("""CREATE TABLE input(at TEXT, seq INTEGER, id TEXT UNIQUE, body TEXT,
                           PRIMARY KEY(at,seq)) WITHOUT ROWID""")
                db.executemany('INSERT INTO input VALUES(?,?,?,?)',
                    ((timestamp(e['at']),e['sequence'],e['id'],json.dumps(e,ensure_ascii=False,
                      separators=(',',':'),sort_keys=True)) for e in events))
        self.manifest=self._manifest()

    def _read(self):
        return sqlite3.connect(self.path.resolve().as_uri()+'?mode=ro&immutable=1',uri=True)

    def _manifest(self):
        checksum=sha256()
        count=0
        with closing(self._read()) as db:
            for body, in db.execute('SELECT body FROM input ORDER BY at,seq'):
                checksum.update(body.encode('utf8')+b'\n')
                count+=1
        return {'count':count,'sha256':checksum.hexdigest()}

    def next_time(self,cursor):
        with closing(self._read()) as db:
            row=db.execute('SELECT at FROM input WHERE (at,seq)>(?,?) ORDER BY at,seq LIMIT 1',cursor).fetchone()
        return row[0] if row else None

    def due(self,stamp,cursor):
        with closing(self._read()) as db:
            rows=db.execute("""SELECT body FROM input WHERE at=? AND (at,seq)>(?,?)
                               ORDER BY at,seq LIMIT 512""",(stamp,*cursor)).fetchall()
        return [json.loads(row[0]) for row in rows]
