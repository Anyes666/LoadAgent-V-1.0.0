"""Run-local sequential observation spool; keeps one encoded row in memory."""

from pathlib import Path
import sqlite3


SCHEMA = """
CREATE TABLE observations(seq INTEGER PRIMARY KEY, business_at TEXT NOT NULL UNIQUE,
 at_epoch REAL NOT NULL, geometry_version TEXT NOT NULL, event_seq INTEGER NOT NULL,
 content BLOB NOT NULL, content_sha256 TEXT NOT NULL);
CREATE INDEX observation_at ON observations(at_epoch);
CREATE TABLE header(content BLOB NOT NULL);
"""


class ObservationSpool:
    def __init__(self, path):
        self.path = Path(path)
        if self.path.exists():
            raise ValueError("不覆盖已有观察暂存库")
        self.db = sqlite3.connect(self.path)
        self.db.executescript(SCHEMA)
        self.count = 0

    def append(self, at, epoch, geometry, event_seq, content, checksum):
        self.count += 1
        self.db.execute(
            "INSERT INTO observations VALUES(?,?,?,?,?,?,?)",
            (self.count, at, epoch, geometry, event_seq, content, checksum),
        )
        # Bounded SQLite cache and transactions; never hold a Python frame buffer.
        if self.count % 32 == 0:
            self.db.commit()

    def seal(self, header):
        self.db.execute("INSERT INTO header VALUES(?)", (header,))
        self.db.commit()

    def close(self):
        self.db.close()
