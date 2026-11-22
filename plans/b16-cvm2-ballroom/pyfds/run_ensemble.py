"""Run the pyFDS-Evac side of the C/VM2 ballroom study (#808).

Ten seeds, rerouting off and on, on the fire run of FDS 6.7.7. Each run
writes exits.csv, fed.csv (per-agent exit time and FED) and the log to
<DATA>/pyfds/<variant>/seedNN/. A run that has its fed.csv is skipped, so the
script can be restarted.

    python run_ensemble.py [--data DIR] [--seeds 1-10] [--variants off on]
"""

import argparse
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).parent
DEFAULT_DATA = Path.home() / "sciebo/fds-evac-data/cvm2-ballroom"
VARIANT_FLAGS = {"on": [], "off": ["--no-enable-rerouting"]}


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


def run_one(data, fire, variant, seed):
    out = data / "pyfds" / f"reroute_{variant}" / f"seed{seed:02d}"
    if (out / "fed.csv").exists():
        print(f"skip {variant} seed {seed}")
        return
    out.mkdir(parents=True, exist_ok=True)
    cmd = [
        "pyfds-evac",
        "--scenario",
        str(HERE / "scenario"),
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
        for seed in parse_seeds(a.seeds):
            run_one(a.data, fire, variant, seed)


if __name__ == "__main__":
    main()
