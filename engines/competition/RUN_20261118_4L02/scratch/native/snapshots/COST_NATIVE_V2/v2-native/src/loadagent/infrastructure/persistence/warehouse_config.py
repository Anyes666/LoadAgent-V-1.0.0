"""One explicit local warehouse configuration, separate from saved history."""

from pathlib import Path
import json, os, threading
from src.loadagent.domain.fixed_warehouse import default_profile, validate_profile, revision


class WarehouseConfigStore:
    def __init__(self, root):
        self.path = Path(root) / "warehouse-config.json"
        self._lock = threading.RLock()
        marker = self.path.with_name("warehouse-config-initialized.json")
        if not self.path.exists():
            if marker.exists():
                raise ValueError("仓库配置丢失，禁止静默重建默认车池")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._write(default_profile())
            marker.write_text('{"schema":"warehouse-config-initialized-v1"}\n', "utf-8")
        self.load()

    def _write(self, data):
        pending = self.path.with_suffix(".pending")
        with pending.open("w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(pending, self.path)

    def load(self):
        with self._lock:
            p = validate_profile(json.loads(self.path.read_text("utf-8")))
            return {**p, "revision": revision(p)}

    def save(self, raw, expected):
        with self._lock:
            if not expected or self.load()["revision"] != expected:
                raise ValueError("仓库配置已变化，请刷新后重新保存")
            self._write(validate_profile(raw))
            return self.load()
