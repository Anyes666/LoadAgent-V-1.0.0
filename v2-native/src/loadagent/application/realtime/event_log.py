from __future__ import annotations
import json, os
from pathlib import Path
from threading import Lock


class JsonlEventLog:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = Lock()

    def append(self, event: dict):
        line = json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n"
        with self._lock:
            self.path.open("a", encoding="utf-8").write(line)

    def read(self):
        if not self.path.exists():
            return []
        return [
            json.loads(x) for x in self.path.read_text(encoding="utf-8").splitlines() if x.strip()
        ]

    def checkpoint(self, state: dict):
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path.with_suffix(".checkpoint.json"))

    def load_checkpoint(self):
        p = self.path.with_suffix(".checkpoint.json")
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
