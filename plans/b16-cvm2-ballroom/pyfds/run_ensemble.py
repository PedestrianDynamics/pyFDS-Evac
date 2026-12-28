"""Run the pyFDS-Evac side of the C/VM2 ballroom study (#808).

Ten seeds, rerouting off and on, on the fire run of FDS 6.7.7. The variant
``split`` forces the exit counts of FDS+Evac, with rerouting off. The exits in
``scenario/`` were moved by hand from the 0.5 m strips that ``pyfds-evac init``
writes on the room side to 0.1 m past the inner wall face, so that everyone
passes the 2 m door opening. Each run
writes exits.csv, fed.csv (per-agent exit time and FED) and the log to
<DATA>/pyfds/<variant>/seedNN/. A run that has its fed.csv is skipped, so the
script can be restarted.

    python run_ensemble.py [--data DIR] [--seeds 1-10] [--variants off on split]
"""

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

from shapely import Polygon, box

HERE = Path(__file__).parent
DEFAULT_DATA = Path.home() / "sciebo/fds-evac-data/cvm2-ballroom"
VARIANT_FLAGS = {
    "on": [],
    "off": ["--no-enable-rerouting"],
    "split": ["--no-enable-rerouting"],
}
# Mean exit counts of the ten FDS+Evac repeats (445.1, 77.6, 432.6, 44.7),
# rounded to 1,000. The people nearest the north wall take the north doors, so
# no group walks against another; exits drawn at random within each half of the
# room locked up in opposing flow in 9 of 10 seeds.
SPLIT = {
    "bw_s": (444, "Ballroom_1", 61.6),
    "be_s": (433, "Ballroom_2", 65.1),
    "bw_n": (78, "Ballroom_1", 61.6),
    "be_n": (45, "Ballroom_2", 65.1),
}


def fire_only_dir(data):
    """Folder with the fire run's files only; fdsreader refuses a folder with
    the _evac and _evmc .smv files beside the fire one."""
    out = data / "pyfds" / "fire_only"
    out.mkdir(parents=True, exist_ok=True)
    chid = "cvm2_ballroom"
    names = [f"{chid}.smv", f"{chid}_hrr.csv", f"{chid}.out"]
    sources = [data / "fire" / n for n in names]
    sources += sorted((data / "fire").glob(f"{chid}_[0-9]*_[0-9]*.sf"))
    for src in sources:
        link = out / src.name
        if not link.is_symlink():
            link.symlink_to(src)
    return out


def split_area(area, north, y_cut):
    """The part of a spawn area north or south of y_cut."""
    room = Polygon(area["coordinates"])
    x0, y0, x1, y1 = room.bounds
    part = room & (box(x0, y_cut, x1, y1) if north else box(x0, y0, x1, y_cut))
    return [list(xy) for xy in part.exterior.coords]


def split_scenario(data):
    """The study scenario with one spawn area and one hard journey per exit."""
    out = data / "pyfds" / "scenario_split"
    raw = json.loads((HERE / "scenario" / "config.json").read_text())
    areas = raw["distributions"]
    raw["journeys_v2"] = [
        {"id": f"to_{e}", "sequence": [e], "allocation": "hard"} for e in SPLIT
    ]
    raw["distributions"] = {
        f"from_{e}": {
            "type": "polygon",
            "coordinates": split_area(areas[name], e.endswith("_n"), y_cut),
            "parameters": {**areas[name]["parameters"], "number": n},
            "journey_weights": [{"journey_id": f"to_{e}", "weight": 1}],
        }
        for e, (n, name, y_cut) in SPLIT.items()
    }
    out.mkdir(parents=True, exist_ok=True)
    shutil.copy(HERE / "scenario" / "geometry.wkt", out)
    (out / "config.json").write_text(json.dumps(raw, indent=2) + "\n")
    return out


def run_one(data, fire, scenario, variant, seed):
    out = data / "pyfds" / f"reroute_{variant}" / f"seed{seed:02d}"
    if (out / "fed.csv").exists():
        print(f"skip {variant} seed {seed}")
        return
    out.mkdir(parents=True, exist_ok=True)
    cmd = [
        "pyfds-evac",
        "--scenario",
        str(scenario),
        "--fds-dir",
        str(fire),
        "--seed",
        str(seed),
        "--smoke-slice-height",
        "2.0",
        "--output-exit-history",
        str(out / "exits.csv"),
        "--output-fed-summary",
        str(out / "fed.csv"),
        *VARIANT_FLAGS[variant],
    ]
    print(f"run {variant} seed {seed}", flush=True)
    with open(out / "run.log", "w") as log:
        done = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT)
    if done.returncode:
        print(f"FAIL {variant} seed {seed}: rc {done.returncode}", file=sys.stderr)
        (out / "fed.csv").unlink(missing_ok=True)


def parse_seeds(text):
    lo, _, hi = text.partition("-")
    return range(int(lo), int(hi or lo) + 1)


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--data", type=Path, default=DEFAULT_DATA)
    p.add_argument("--seeds", default="1-10")
    p.add_argument(
        "--variants", nargs="+", default=["off", "on"], choices=VARIANT_FLAGS
    )
    a = p.parse_args()
    fire = fire_only_dir(a.data)
    for variant in a.variants:
        scenario = split_scenario(a.data) if variant == "split" else HERE / "scenario"
        for seed in parse_seeds(a.seeds):
            run_one(a.data, fire, scenario, variant, seed)


if __name__ == "__main__":
    main()
