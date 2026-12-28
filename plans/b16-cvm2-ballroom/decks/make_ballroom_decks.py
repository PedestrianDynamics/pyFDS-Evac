"""Write the FDS 6.7.7 + FDS+Evac decks of the C/VM2 Grand Ballroom (#808).

One template, three steps (A init, B fire + FED, C MC repeat). The decks differ
only in the &MISC line and share one CHID, as FDS+Evac requires.

    python make_ballroom_decks.py [--t-end 1200] [--fire-dx 0.25] [--evac-dx 0.4]
                                  [--chid cvm2_ballroom] [--out DIR]

Geometry, fire and door positions follow the function-centre study
(fds-evac-data/cvm2-function-centre, build/make_decks.py): ballroom x 20-40,
y 20-70, walls 0.2 m, burner 2.4 x 2.4 x 0.4 m at the room centre. Only
namelists of FDS 6.7.7 are used. Tags: [P] published value, [A] assumed.
"""

import argparse
import math
from pathlib import Path

X0, X1 = 20.0, 40.0  # ballroom wall faces (outer faces x 20 and 40.2)
Y0, Y1 = 20.0, 70.0
WALL = 0.2
Z_TOP = 5.0
PAD = 2.0  # air outside the east and west walls
STRIP = (28.0, 32.0)  # x range of the last fire mesh; contains the burner (x 28.8-31.2)
DOOR_W, DOOR_H = 1.9, 2.1  # double door, 2 x 0.95 m leaves [P]
DOOR_Y = (31.5, 61.5)  # door centres along the west and east walls
EVAC_Z = (0.4, 1.6)
STEP_FLAG = {
    "A": "EVACUATION_INITIALIZATION",
    "B": "EVACUATION_WRITE_FED",
    "C": "EVACUATION_MC_MODE",
}
EXITS = (("bw_s", "W", 0), ("bw_n", "W", 1), ("be_s", "E", 0), ("be_n", "E", 1))


def x_east(dx):
    nx = math.ceil((X1 + WALL - X0 + 2 * PAD) / dx - 1e-9)
    return X0 - PAD + nx * dx


def split_cells(lo, hi, parts, dx):
    """Cut [lo, hi] into `parts` pieces of near-equal whole cells: (start, end, cells)."""
    total = round((hi - lo) / dx)
    base, extra = divmod(total, parts)
    out, start = [], lo
    for k in range(parts):
        n = base + (1 if k < extra else 0)
        out.append((start, start + n * dx, n))
        start += n * dx
    return out


def fire_meshes(dx):
    """Seven side meshes, then a full-length strip through the room centre.

    FDS 6.7.7 writes the FED file on the last MPI rank, which sets up only its
    own mesh and that mesh's neighbours (read.f90, the commented-out fix near
    PROCESS_TRANS). The last fire mesh therefore has to touch every other one.
    """
    x_lo, x_hi = X0 - PAD, x_east(dx)
    nz = round(Z_TOP / dx)
    ny_all = round((Y1 - Y0) / dx)
    side = [(x_lo, STRIP[0], 4), (STRIP[1], x_hi, 3)]
    blocks = []
    for xa, xb, n_y in side:
        nx = round((xb - xa) / dx)
        for ya, yb, ny in split_cells(Y0, Y1, n_y, dx):
            blocks.append((xa, xb, ya, yb, nx, ny))
    blocks.append(
        (STRIP[0], STRIP[1], Y0, Y1, round((STRIP[1] - STRIP[0]) / dx), ny_all)
    )
    lines = [
        f"! --- {len(blocks)} fire meshes, one MPI process each; the last one touches all others ---"
    ]
    for i, (xa, xb, ya, yb, nx, ny) in enumerate(blocks):
        lines.append(
            f"&MESH ID='M{i + 1}', IJK={nx},{ny},{nz}, XB={xa},{xb},{ya},{yb},0,{Z_TOP} /"
            f"  ! {nx * ny * nz} cells"
        )
    return lines


def door_holes():
    lines = []
    for name, side, k in EXITS:
        x_lo = X0 - 0.1 if side == "W" else X1 - 0.1
        yc = DOOR_Y[k]
        lines.append(
            f"&HOLE XB={x_lo},{x_lo + WALL + 0.2},{yc - DOOR_W / 2:.2f},{yc + DOOR_W / 2:.2f},0,{DOOR_H} /"
            f"  ! door {name}, open throughout"
        )
    return lines


def geometry(x_east):
    return [
        "! --- Ballroom shell: walls 0.2 m, doors open throughout (the evacuation geometry is static) ---",
        f"&OBST XB={X0},{X0 + WALL},{Y0},{Y1},0,{Z_TOP} /  ! west wall",
        f"&OBST XB={X1},{X1 + WALL},{Y0},{Y1},0,{Z_TOP} /  ! east wall",
        f"&OBST XB={X0},{X1 + WALL},{Y0},{Y0 + WALL},0,{Z_TOP} /  ! south wall",
        f"&OBST XB={X0},{X1 + WALL},{Y1 - WALL},{Y1},0,{Z_TOP} /  ! north wall",
        *door_holes(),
        f"&VENT XB={X0 - PAD},{X0 - PAD},{Y0},{Y1},0,{Z_TOP}, SURF_ID='OPEN' /",
        f"&VENT XB={x_east},{x_east},{Y0},{Y1},0,{Z_TOP}, SURF_ID='OPEN' /",
    ]


def fire():
    return [
        "! --- Design fire: fast t2, 0.0469 kW/s2, to 2700 kW at 239.9 s, then constant (C/VM2 p. 199, 202) [P] ---",
        "! Fuel CH2.686O0.592 as in the function-centre study (C from the CO2, CO and soot yields) [A].",
        "&REAC FUEL='CVM2_FUEL', C=1, H=2.6856, O=0.5920, SOOT_YIELD=0.07, CO_YIELD=0.04,",
        "      HEAT_OF_COMBUSTION=20000, RADIATIVE_FRACTION=0.35 /",
        "&SURF ID='FIRE', HRRPUA=468.75, TAU_Q=-239.9, COLOR='RED' /",
        "&OBST XB=28.8,31.2,43.8,46.2,0,0.4, SURF_IDS='FIRE','INERT','INERT' /  ! burner, room centre, top at 0.4 m",
    ]


def slices():
    out = [
        "! --- Slices read by both models (FDS+Evac reads the fire mesh directly) ---"
    ]
    for z in (2.0, 1.6):
        out += [
            f"&SLCF PBZ={z}, QUANTITY='EXTINCTION COEFFICIENT' /",
            f"&SLCF PBZ={z}, QUANTITY='VOLUME FRACTION', SPEC_ID='CARBON MONOXIDE' /",
            f"&SLCF PBZ={z}, QUANTITY='VOLUME FRACTION', SPEC_ID='CARBON DIOXIDE' /",
            f"&SLCF PBZ={z}, QUANTITY='VOLUME FRACTION', SPEC_ID='OXYGEN' /",
            f"&SLCF PBZ={z}, QUANTITY='TEMPERATURE' /",
        ]
    return out


def evac_meshes(dx):
    # Whole cells from the outer wall faces x 20, y 20, so walls stay on the grid.
    pad = math.ceil(0.4 / dx - 1e-9) * dx
    x_lo, y_lo = X0 - pad, Y0 - pad
    nx = math.ceil((X1 + WALL + 0.2 - x_lo) / dx - 1e-9)
    ny = math.ceil((Y1 + pad - y_lo) / dx - 1e-9)
    x_hi, y_hi = x_lo + nx * dx, y_lo + ny * dx
    return [
        "! --- Evacuation mesh, one cell in z; its picks OBST between z 0.4 and 1.6 m ---",
        f"&MESH IJK={nx},{ny},1, XB={x_lo:g},{x_hi:g},{y_lo:g},{y_hi:g},{EVAC_Z[0]},{EVAC_Z[1]},",
        "      EVAC_Z_OFFSET=1.0, EVACUATION=.TRUE., EVAC_HUMANS=.TRUE., ID='BallroomEvac' /",
    ]


def exits():
    out = [
        "! --- Four exit planes at the outer wall faces; every agent knows all four [A] ---"
    ]
    for name, side, k in EXITS:
        yc = DOOR_Y[k]
        y_lo, y_hi = yc - DOOR_W / 2, yc + DOOR_W / 2
        x_face, x_in, ior = (
            (X0, X0 + WALL + 0.2, -1) if side == "W" else (X1 + WALL, X1 - 0.2, +1)
        )
        out.append(
            f"&EXIT ID='{name}', IOR={ior}, XYZ={x_in},{yc},1.0, "
            f"XB={x_face},{x_face},{y_lo:.2f},{y_hi:.2f},{EVAC_Z[0]},{EVAC_Z[1]} /"
        )
    return out


def people():
    names = ",".join(f"'{n}'" for n, _, _ in EXITS)
    probs = ",".join("1.0" for _ in EXITS)
    return [
        "! --- Agents: constant detection + notification 66 + 30 = 96 s, pre-travel 30 s (C/VM2 p. 203) [P] ---",
        "! Constant body size and free speed so the intrinsic flow differences stay visible [A]:",
        "! DIA_MEAN 0.51 m is the guide's Adult mean; VEL_MEAN 1.2 m/s is the C/VM2 cap (p. 102).",
        "&PERS ID='Adult', DEFAULT_PROPERTIES='Adult',",
        "      DET_EVAC_DIST=0, DET_MEAN=96.0, PRE_EVAC_DIST=0, PRE_MEAN=30.0,",
        "      DIAMETER_DIST=0, DIA_MEAN=0.51, VELOCITY_DIST=0, VEL_MEAN=1.2,",
        "      HUMAN_SMOKE_HEIGHT=2.0, OUTPUT_SPEED=.TRUE., OUTPUT_FED=.TRUE. /",
        "! 1000 people on 1.0 m2 each, evenly distributed over the room (Table B1 p. 190) [P]",
        "&EVAC ID='Ballroom', NUMBER_INITIAL_PERSONS=1000,",
        f"      XB={X0 + WALL},{X1},{Y0 + WALL},{Y1 - WALL},{EVAC_Z[0]},{EVAC_Z[1]},",
        f"      AGENT_TYPE=2, KNOWN_DOOR_NAMES={names}, KNOWN_DOOR_PROBS={probs}, PERS_ID='Adult' /",
    ]


def deck(step, chid, t_end, fire_dx, evac_dx):
    head = [
        f"&HEAD CHID='{chid}', TITLE='C/VM2 Grand Ballroom, fire CF, FDS+Evac step {step}' /",
        "",
        "! Generated by make_ballroom_decks.py; do not edit by hand.",
        "! Redrawn from MBIE (2012), C/VM2 Commentary, Appendix B (see #808). [P] published, [A] assumed.",
        "",
        *fire_meshes(fire_dx),
        "",
        *evac_meshes(evac_dx),
        "",
        f"&TIME T_END={t_end} /",
        f"&MISC {STEP_FLAG[step]}=.TRUE. /",
        "&DUMP DT_SLCF=1.0, DT_HRR=1.0, DT_RESTART=60.0 /",
        "",
        *fire(),
        "",
        *geometry(x_east(fire_dx)),
        "",
        *slices(),
        "",
        *exits(),
        "",
        *people(),
        "",
        "&TAIL /",
    ]
    return "\n".join(head) + "\n"


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--t-end", type=float, default=1200.0)
    p.add_argument("--fire-dx", type=float, default=0.25)
    p.add_argument("--evac-dx", type=float, default=0.4)
    p.add_argument("--chid", default="cvm2_ballroom")
    p.add_argument("--out", type=Path, default=Path(__file__).parent)
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    for step in STEP_FLAG:
        path = a.out / f"{a.chid}_{step}.fds"
        path.write_text(deck(step, a.chid, a.t_end, a.fire_dx, a.evac_dx))
        print(path)


if __name__ == "__main__":
    main()
