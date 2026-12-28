"""Compare FDS+Evac and pyFDS-Evac on the C/VM2 ballroom (#808).

Reads the ten FDS+Evac repeats (mcNN/*_evmc.csv) and the pyFDS-Evac runs
(pyfds/reroute_{off,on,split}/seedNN) under DATA, and the fire field for ASET.
Writes summary.md, summary.json and egress_curves.png to DATA/analysis/.

    python analyse.py [--data DIR]
"""

import argparse
import json
from pathlib import Path

import matplotlib
import numpy as np
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

CHID = "cvm2_ballroom"
EXITS = ("bw_s", "bw_n", "be_s", "be_n")
VARIANTS = ("off", "on", "split")
ROOM = (20.2, 40.0, 20.2, 69.8)  # inside the ballroom walls
T_END = 1200.0
HAND_RSET = 276.0  # C/VM2 p. 205
COLOURS = {"FDS+Evac": "#0072B2", "off": "#E69F00", "on": "#009E73", "split": "#CC79A7"}
LABELS = {
    "FDS+Evac": "FDS+Evac 6.7.7",
    "off": "pyFDS-Evac, rerouting off",
    "on": "pyFDS-Evac, rerouting on",
    "split": "pyFDS-Evac, forced split",
}
DEFAULT_DATA = Path.home() / "sciebo/fds-evac-data/cvm2-ballroom"


def door_flow(times):
    """Persons per second between the 10th and the 90th percentile exit."""
    t = np.sort(times)
    a, b = int(0.1 * t.size), int(0.9 * t.size) - 1
    return (b - a) / (t[b] - t[a])


def fdsevac_flows(path):
    """Door flows from the cumulative counters: each step up is a time."""
    a = np.loadtxt(path, delimiter=",", skiprows=3)
    counts = a[:, 3:7].astype(int)
    steps = np.diff(counts, axis=0, prepend=0)
    return [door_flow(np.repeat(a[:, 0], steps[:, j])) for j in range(len(EXITS))]


def pyfds_flows(folder):
    runs = pd.read_csv(folder / "fed.csv").merge(
        pd.read_csv(folder / "exits.csv"), on="agent_id"
    )
    times = runs.dropna(subset="exit_time_s").groupby("exit_id").exit_time_s
    return times.apply(door_flow).reindex(EXITS).tolist()


def fdsevac_run(path):
    """(last exit s, exits [4], times, outside) of one EVACUATION_MC_MODE repeat."""
    a = np.loadtxt(path, delimiter=",", skiprows=3)
    t, inside = a[:, 0], a[:, 1]
    done = np.flatnonzero(inside == 0)
    last = t[done[0]] if done.size else np.nan
    return last, a[-1, 3:7], t, 1000 - inside, a[:, 13].max()


def pyfds_run(folder):
    fed = pd.read_csv(folder / "fed.csv")
    exits = pd.read_csv(folder / "exits.csv")
    left = fed.exit_time_s.dropna().to_numpy()
    counts = exits.exit_id.value_counts().reindex(EXITS, fill_value=0).to_numpy()
    return left.max(), counts, np.sort(left), int(fed.censored.sum()), fed.fed_max.max()


def load_fdsevac(data):
    paths = sorted(data.glob(f"mc*/{CHID}_evmc.csv"))
    runs = [fdsevac_run(p) for p in paths]
    return {
        "flows": np.array([fdsevac_flows(p) for p in paths]),
        "last": np.array([r[0] for r in runs]),
        "exits": np.array([r[1] for r in runs]),
        "curves": [(r[2], r[3]) for r in runs],
        "fed_max": max(r[4] for r in runs),
    }


def load_pyfds(data, variant):
    folders = sorted((data / "pyfds" / f"reroute_{variant}").glob("seed*"))
    folders = [f for f in folders if (f / "fed.csv").exists()]
    runs = [pyfds_run(f) for f in folders]
    return {
        "flows": np.array([pyfds_flows(f) for f in folders]),
        "last": np.array([r[0] for r in runs]),
        "exits": np.array([r[1] for r in runs]),
        "curves": [(r[2], np.arange(1, len(r[2]) + 1)) for r in runs],
        "censored": [r[3] for r in runs],
        "fed_max": max(r[4] for r in runs),
    }


def room_crossings(data):
    """First time FED (toxic, 0.3) is reached at each room node at 2 m, s."""
    from pyfds_evac.analysis.fds_fields import AsetCriteria, read_crossings

    criteria = AsetCriteria(
        visibility_limit_m=None, temperature_c=None, fed=0.3, heat_fed=None
    )
    (c,) = read_crossings(
        str(data / "pyfds" / "fire_only"), criteria, slice_height_m=2.0
    )
    x0, x1, y0, y1 = ROOM
    inside = (c.x >= x0) & (c.x <= x1) & (c.y >= y0) & (c.y <= y1)
    return c.first_s[inside]


def stats(last):
    return {
        "n": int(last.size),
        "mean": float(last.mean()),
        "sd": float(last.std(ddof=1)) if last.size > 1 else float("nan"),
        "min": float(last.min()),
        "max": float(last.max()),
        "p95": float(np.percentile(last, 95)),
    }


def exit_shares(exits):
    return (100 * exits.mean(axis=0) / exits.sum(axis=1).mean()).tolist()


def table(results, first, fed_max_fdsevac):
    lines = [
        "| Model | n | mean last exit (s) | SD (s) | range (s) | 95 % quantile (s) |",
        "|---|---|---|---|---|---|",
    ]
    for key, r in results.items():
        s = stats(r["last"])
        lines.append(
            f"| {LABELS[key]} | {s['n']} | {s['mean']:.1f} | {s['sd']:.1f} | "
            f"{s['min']:.0f}-{s['max']:.0f} | {s['p95']:.1f} |"
        )
    lines += ["", "| Model | " + " | ".join(f"{e} (%)" for e in EXITS) + " |"]
    lines.append("|---|" + "---|" * len(EXITS))
    for key, r in results.items():
        lines.append(
            f"| {LABELS[key]} | "
            + " | ".join(f"{v:.1f}" for v in exit_shares(r["exits"]))
            + " |"
        )
    lines += ["", "| Model | " + " | ".join(f"{e} (1/s)" for e in EXITS) + " |"]
    lines.append("|---|" + "---|" * len(EXITS))
    for key, r in results.items():
        flows = " | ".join(f"{v:.2f}" for v in r["flows"].mean(axis=0))
        lines.append(f"| {LABELS[key]} | {flows} |")
    lines += ["", f"C/VM2 hand RSET {HAND_RSET:.0f} s.", "", "Gas FED, agents:"]
    lines.append(f"- FDS+Evac: maximum over agents and repeats {fed_max_fdsevac:.3g}.")
    for key in VARIANTS:
        lines.append(
            f"- {LABELS[key]}: maximum over agents and runs "
            f"{results[key]['fed_max']:.3g}."
        )
    lines += [
        "",
        "Room nodes at FED 0.3 (2.0 m, of %d), from the fire field:" % first.size,
    ]
    for label, t in (
        ("last pyFDS-Evac exit", results["on"]["last"].max()),
        ("last FDS+Evac exit", results["FDS+Evac"]["last"].max()),
        ("end of run", T_END),
    ):
        lines.append(f"- by {t:.0f} s ({label}): {int((first <= t).sum())}")
    lines.append(f"- earliest node: {first.min():.0f} s (at the burner).")
    return "\n".join(lines)


def figure(results, path):
    fig, ax = plt.subplots(figsize=(7, 4.2))
    for key, r in results.items():
        for i, (t, n) in enumerate(r["curves"]):
            ax.plot(
                t,
                n,
                color=COLOURS[key],
                lw=1,
                alpha=0.6,
                label=LABELS[key] if i == 0 else None,
            )
    ax.axvline(HAND_RSET, color="0.4", ls=":", label="C/VM2 hand RSET 276 s")
    ax.set(xlim=(0, 350), ylim=(0, 1020), xlabel="time (s)", ylabel="agents out")
    ax.grid(alpha=0.3)
    ax.legend(loc="upper left", frameon=False, fontsize=8)
    fig.tight_layout()
    fig.savefig(path, dpi=150)


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--data", type=Path, default=DEFAULT_DATA)
    a = p.parse_args()
    out = a.data / "analysis"
    out.mkdir(exist_ok=True)
    results = {"FDS+Evac": load_fdsevac(a.data)}
    for variant in VARIANTS:
        results[variant] = load_pyfds(a.data, variant)
    first = room_crossings(a.data)
    text = table(results, first, results["FDS+Evac"]["fed_max"])
    (out / "summary.md").write_text(text + "\n")
    summary = {
        k: {**stats(r["last"]), "exit_share_pct": exit_shares(r["exits"])}
        for k, r in results.items()
    }
    summary["room_nodes_fed_0.3_by_end"] = int((first <= T_END).sum())
    (out / "summary.json").write_text(json.dumps(summary, indent=1))
    figure(results, out / "egress_curves.png")
    print(text)


if __name__ == "__main__":
    main()
