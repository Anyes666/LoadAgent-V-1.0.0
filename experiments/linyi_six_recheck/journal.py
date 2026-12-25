"""Append-only event stream. New trace, empty candidate cache, no raw registration times."""
import gzip
import json
from contextlib import contextmanager

from experiments.linyi_public_fifo.inputs import require


@contextmanager
def journal(path):
    with path.open("xb") as base, gzip.GzipFile(filename="", fileobj=base, mode="wb",
                                                compresslevel=4, mtime=0) as stream:
        def record(kind, value):
            stream.write((json.dumps([kind, value], ensure_ascii=False, separators=(",", ":"))+
                          "\n").encode("utf-8"))
            if kind in ("event", "slot_start"):
                stream.flush()

        yield record


def parse(records, scans=None, step=None):
    events, candidates = [], []
    slot = query = None
    for kind, data in records:
        if kind == "slot_start":
            require(slot is None and query is None and type(data) is int and data == len(events), "slot order")
            slot = data
        elif kind == "candidate_start":
            require(slot is not None and query is None and type(data) is list and data
                    and all(type(i) is int and i > 0 for i in data), "bad query")
            if scans is not None:
                require(all(i <= len(scans) and scans[i-1] <= slot*step for i in data), "unrevealed ticket")
            query = data
        elif kind == "candidate":
            require(slot is not None and query is not None and data["tickets"] == query, "query order")
            candidates.append(data)
            query = None
        elif kind == "event":
            require(slot is not None and query is None and slot == data["slot"], "unclosed query or slot")
            events.append(data)
            slot = None
        else:
            raise ValueError("unknown journal entry")
    require(events and slot is None and query is None, "truncated journal")
    return events, candidates


def read_trace(out, key, arm, scans=None, step=None):
    with gzip.open(out/"traces"/f"{key}_{arm}.jsonl.gz", "rt", encoding="utf-8") as f:
        return parse((json.loads(line) for line in f), scans, step)
