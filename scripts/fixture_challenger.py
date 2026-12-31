"""DYN2 shadow only. No arrival shrink, including in prior observations."""

import hashlib
import json

from scripts.fixture_dynamic import simulate
from scripts.fixture_independent import LEAGUES, europe, prepare
from scripts.fixture_metrics import metrics
from scripts.fixture_reserve import ROOT

VERSIONS = ("lean1", "ad1", "dyn1", "dyn2")


def dyn2(games, stats, **kwargs):
    return simulate([dict(g, arrivals=[0, 0]) for g in games], stats, **kwargs)


def compare(rows):
    return {k: metrics([(r[k], r["actual"]) for r in rows]) for k in VERSIONS}


def validate():
    games, stats, sheets, _ = europe(2021)
    prepare(games, stats, sheets)
    rows = list(simulate(games, stats, divisions_set=LEAGUES))
    for r, d in zip(rows, dyn2(games, stats, divisions_set=LEAGUES), strict=True):
        assert d["fixture_id"] == r["fixture_id"]
        r["dyn2"] = d["dyn1"]
        r["complete"] = all((r["fixture_id"], s) in sheets for s in ("home", "away"))
    groups = {
        "all": rows,
        "europe": [r for r in rows if r["league"] not in LEAGUES],
        "arrivals": [r for r in rows if any(r["arrivals"])],
        "complete": [r for r in rows if r["complete"]],
    }
    result = {}
    for k, batch in groups.items():
        scores = compare(batch)
        result[k] = scores
        print(
            k,
            len(batch),
            {m: (round(v["brier"], 6), round(v["accuracy"], 5)) for m, v in scores.items()},
        )
    raw = json.dumps(dict(rows=rows, metrics=result), sort_keys=True, allow_nan=False).encode()
    if (
        hashlib.sha256(raw).hexdigest()
        != "ca6346328ae2bc0ff838cb6cd4fb2361193ddba20c459b5c685ff31b21a9c796"
    ):
        raise ValueError("frozen 2021/22 replay drift")
    ROOT.mkdir(exist_ok=True, parents=True)
    path = ROOT / "tm21.json"
    if path.exists() and path.read_bytes() != raw:
        raise ValueError("locked comparison changed")
    if not path.exists():
        path.write_bytes(raw)


if __name__ == "__main__":
    validate()
