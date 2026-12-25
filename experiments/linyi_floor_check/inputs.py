"""Pin the old panel at the source, trace and acceptance levels. No raw time exports."""
from pathlib import Path

from experiments.linyi_public_fifo.inputs import ROOT, digest, read, require
from experiments.linyi_public_fifo.run import files
from experiments.linyi_joint_check.source import prepare
from experiments.linyi_joint_check.run import events_from

HERE = Path(__file__).resolve().parent
DESIGN = "2db342d5ebd2d622a44c909aa1a48e93f88f6e5c5cd4f91cbd96df20cca6ebec"
PROTOCOL = "1d6d3977b2b2921bf462d1b3d5192b81e823ca5dd2b7ddf9b956e9fff6a9510b"


def load_study(cfg, hashes):
    require(digest(HERE/"protocol.md") == PROTOCOL and digest(HERE/"design.json") == DESIGN, "pins")
    require(cfg == read(HERE/"design.json") and cfg["added"] == ["F0","F1"], "registry")
    prior = ROOT/cfg["prior_run"]
    index = ROOT/cfg["prior_index"]
    for name, src, sha in [("prior_run", prior/"manifest.json", cfg["prior_sha256"]),
                           ("prior_index", index, cfg["prior_index_sha256"])]:
        require(digest(src) == sha, "changed upstream")
        hashes[name] = dict(reference=src.relative_to(ROOT.parent).as_posix(), sha256=sha)
    old = read(prior/"manifest.json")
    acceptance = read(index)
    require(old["status"] == "SUCCESS" and old["verified_trajectories"] == 320 and
            old["exit_code"] == 0 and acceptance["run_sha256"] == cfg["prior_sha256"], "previous run")
    require(all(digest(index.parent/p) == h for p,h in acceptance["files"].items()), "previous reports")
    require(all(digest(prior/p) == h for p,h in old["outputs"].items()) and
            len(list((prior/"traces").glob("*.json.gz"))) == 320, "previous traces")
    require(files(prior/"source") == old["source_hashes"] and
            all(digest(ROOT/p) == h for p,h in old["source_hashes"].items()), "frozen sources")
    params = old["parameters"]
    require(cfg["archived"] == params["arms"] and len(cfg["display"]) == 6 and
            set(cfg["display"]) == set(cfg["added"] + cfg["archived"]), "arm identity")
    for field in ("profiles","archive_filter","n_files","rules","pack","clock","selection",
                  "wait","release","computation"):
        require(params[field] == cfg[field], "comparability: "+field)
    inputs = {}
    cases, clocks, screen = prepare(params, inputs)
    require(inputs == old["data_hash"] and screen == read(prior/"screen.json"), "clock or cargo drift")
    hashes.update(inputs)
    return cases, clocks, screen, read(prior/"results.json")


def trace(out, cfg, key, arm):
    parent = out if arm in cfg["added"] else ROOT/cfg["prior_run"]
    return events_from(parent/"traces"/f"{key}_{arm}.json.gz")


def protected(stats):
    # Full-precision waiting levels remain reproducible only with the private input.
    return {k:v for k,v in stats.items() if k not in ("wait_s","max_s")}
