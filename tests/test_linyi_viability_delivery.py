"""Offline bundle regressions from the first extraction. No workbench or private input writes."""
import hashlib
import json
import pytest
from experiments.linyi_viability.acceptance import check_research
from experiments.linyi_viability.verify_delivery import check_control


def test_study_is_alongside_receipts_and_paths_are_checked(tmp_path):
    p=tmp_path/"research"
    p.mkdir()
    body=b"[]"
    (p/"citations.json").write_bytes(body)
    target=p/"evidence_manifest.json"
    record={"path":"citations.json","sha256":hashlib.sha256(body).hexdigest()}
    obj=dict(file_count=1,files=[record])
    target.write_text(json.dumps(obj),encoding="utf8")
    check_research(tmp_path)
    record["path"]="../unrelated.json"
    (tmp_path/"unrelated.json").write_bytes(body)
    target.write_text(json.dumps(obj),encoding="utf8")
    with pytest.raises(ValueError):
        check_research(tmp_path)


def test_recomputed_bounds_do_not_confer_transfer_rights():
    computed={"cashWindows":7,"windows":13}
    saved=dict(computed,authorized=False)
    check_control(computed,saved,dict(saved))
    for changed in (computed,dict(saved,authorized=True),dict(saved,authorized=0),
                    dict(saved,windows=12),dict(saved,extra=0)):
        with pytest.raises(ValueError):
            check_control(computed,changed,saved)
        with pytest.raises(ValueError):
            check_control(computed,saved,changed)
