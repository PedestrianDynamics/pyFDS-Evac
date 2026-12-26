---
title: "The C/VM2 Grand Ballroom in FDS+Evac and pyFDS-Evac"
linkTitle: "C/VM2 ballroom (FDS+Evac and pyFDS-Evac)"
weight: 2
---

One fire, two evacuation models. The case is the Grand Ballroom of the
C/VM2 worked example (MBIE 2012, Appendix B, design scenario CF): 1,000
people in a 20 × 50 m room with four double doors and a growing fire at the
centre. The same FDS 6.7.7 fire run drives FDS+Evac (the evacuation module
shipped with FDS up to 6.7.7) and pyFDS-Evac. This page reports what each
model does, where they differ and what we can and cannot say about why.

{{< callout type="info" >}}
This is a comparison of two research models, not a validation of either.
Neither has been compared with an observed evacuation of this building. The
deck is a ballroom after C/VM2 Appendix B, not the example itself: door
positions, fuel and open doors are our choices ([A] below). The page gives no
design or safety verdict.
{{< /callout >}}

## The result in brief

| Model | Runs | Last exit, mean ± SD (s) | Range (s) | 95 % quantile (s) |
|---|---|---|---|---|
| FDS+Evac 6.7.7 | 10 | 283.4 ± 2.6 | 279–288 | 287.1 |
| pyFDS-Evac, rerouting off | 10 | 182.3 ± 1.6 | 179–184 | 184.2 |
| pyFDS-Evac, rerouting on | 10 | 183.1 ± 1.9 | 179–185 | 185.1 |
| pyFDS-Evac, forced split | 10 | 234.3 ± 1.2 | 232–236 | 236.1 |

The C/VM2 hand calculation gives 276 s (RSET = 66 + 30 + 30 + 150 s, flow
governs). Each model's time includes the 126 s of detection, notification
and pre-movement that both are given. The two models differ by 101 s, 36 %
of the FDS+Evac value. With the exit split of FDS+Evac forced on pyFDS-Evac,
49 s remain: about half of the difference comes with the exit split. The ten-seed ranges do not overlap, so the
agreement bound declared before the runs (95 % quantiles within 10 %, same
range overlap) is not met. The result is reported as a model difference.

| Model | bw_s (%) | bw_n (%) | be_s (%) | be_n (%) |
|---|---|---|---|---|
| FDS+Evac 6.7.7 | 44.5 | 7.8 | 43.3 | 4.5 |
| pyFDS-Evac, rerouting off | 25.8 | 23.7 | 26.8 | 23.7 |
| pyFDS-Evac, rerouting on | 26.5 | 23.5 | 26.8 | 23.2 |
| pyFDS-Evac, forced split | 44.4 | 7.8 | 43.3 | 4.5 |

![Agents out against time. Ten FDS+Evac repeats and ten pyFDS-Evac seeds per variant start leaving at 126 s. pyFDS-Evac reaches 1,000 at 179 to 185 s with rerouting on or off, and at 232 to 236 s with the FDS+Evac exit split forced. FDS+Evac rises at a constant slope after about 150 s and reaches 1,000 at 279 to 288 s. A dotted line marks the C/VM2 hand RSET of 276 s.](/images/studies/cvm2-ballroom/egress_curves.png)

The curves of pyFDS-Evac with rerouting off and on lie on top of each other.
In both models the occupants leave before the smoke reaches them (below), so
the fire has no effect on the egress time and the comparison is between the
evacuation models, not between their smoke couplings.

## Fire and exposure

- The fire is the C/VM2 design fire: fast t², 0.0469 kW/s², to 2,700 kW at
  239.9 s, then constant; 0.25 m fire mesh, 1,200 s, 8 MPI meshes.
- Maximum gas FED over all agents and runs: 0.0035 in FDS+Evac, 0.0010 in
  pyFDS-Evac. Nobody is incapacitated in either.
- At the 2.0 m slice, FED 0.3 is first reached at 245 s, at the burner. By
  the last pyFDS-Evac exit (236 s) no node of the room has reached it; by the
  last FDS+Evac exit (288 s), 5 of 16,480 have; by 1,200 s, 15,982 have.
  This is a room-wide screen from the fire field. It is **not** the C/VM2
  ASET, which is defined along the path of the last occupant. Both models'
  occupants are out well before the smoke reaches their paths, so ASET along
  those paths is later than either last exit. The ISO 13571 FED(CO) form
  that C/VM2 uses is not computed here: both tools use the Purser form of
  FDS+Evac.

## Where the models differ

Two differences show in the data. The forced-split runs separate them.

1. **Exit choice.** FDS+Evac sends 88 % of the occupants through the two
   south doors; pyFDS-Evac splits about equally. The room and the four
   doors are symmetric about y = 45 m and all four doors are known to every
   agent in both models. The preference repeats in all ten FDS+Evac
   repeats. We have not traced why FDS+Evac prefers the south doors. Forcing
   its split on pyFDS-Evac moves the last exit from 182 to 234 s, 52 of the
   101 s.
2. **Door flow.** The remaining 49 s go with faster doors in pyFDS-Evac:

| Model | bw_s (1/s) | bw_n (1/s) | be_s (1/s) | be_n (1/s) |
|---|---|---|---|---|
| FDS+Evac 6.7.7 | 3.11 | 2.34 | 2.83 | 2.38 |
| pyFDS-Evac, rerouting off | 5.33 | 4.93 | 5.29 | 5.04 |
| pyFDS-Evac, rerouting on | 5.33 | 4.88 | 5.28 | 4.99 |
| pyFDS-Evac, forced split | 4.41 | 3.83 | 4.27 | 3.14 |

Persons per second between the 10th and 90th percentile exit of each door,
mean of ten runs. C/VM2 caps a double door at 100 persons per minute, 1.67
per second. Both models are above it: the south doors of FDS+Evac by a factor
of 1.8, the doors of pyFDS-Evac by 2 to 3. FDS+Evac ends near the
hand calculation although its doors are faster and its crowd is not split
evenly as the calculation assumes; the two deviations offset each other.

In the forced split, the people nearest the north wall take the north doors,
so no group walks against another. A first version drew the exits at random
within each half of the room; 9 of its 10 seeds locked up in opposing flow,
and it is not used.

Aligned in both models ([P] published, [A] assumed): 1,000 people
evenly over 1,000 m² [P]; constant detection and notification 66 + 30 s and
pre-travel 30 s [P], 126 s in both; free speed 1.2 m/s, the C/VM2 cap [A];
body size constant, 0.51 m diameter in FDS+Evac and 0.15 m radius in
pyFDS-Evac [A]; four 1.9 × 2.1 m doors open throughout [A]; smoke read at
2.0 m [P]; heat dose off in both.

**Exit areas.** `pyfds-evac init` writes an exit as a strip 0.5 m deep on the
room side ([Start from an FDS deck](start-from-fds-deck.md)). Here that
removed people before they reached the door opening, up to 0.5 m inside the
room. The exits of this study therefore start 0.1 m past the inner wall face,
so everyone enters the opening. With the strips of `init` the last exit is
172.7 s instead of 182.3 s.

## What would change the reading

- **Evacuation grid.** FDS+Evac snaps doors and obstacles to its 0.4 m
  evacuation grid and reads the fire per evacuation cell. Not yet run at a
  second grid size (`--evac-dx 0.25`); until it is, a difference should not
  be read as a model difference alone.
- **Operational model.** JuPedSim's `SocialForceModel` instead of the
  default would show how much of the flow is the model's.

## Reproduce

The data are in the sciebo folder `fds-evac-data/cvm2-ballroom` (fire slices,
FDS+Evac outputs, run records). The scripts are in
`plans/b16-cvm2-ballroom/`:

```bash
python decks/make_ballroom_decks.py --out decks      # the three FDS decks
bash hpc/submit_ballroom.sh --init-deck ... --go     # JURECA chain, see hpc/transfer.md
python pyfds/run_ensemble.py                         # pyFDS-Evac, 20 runs
python pyfds/run_ensemble.py --variants split        # forced exit split, 10 runs
python pyfds/analyse.py                              # tables and figure
```

Recorded versions: FDS 6.7.7 (`FDS6.7.7-0-gfe0d4ef`, GCC 14.3.0,
ParaStationMPI 5.13.0-1, JURECA, jobs 15901027 to 15901038, fire step 4 h
46 min on 8 processes), JuPedSim 1.4.2, fdsreader 1.14.0, pyFDS-Evac from the
branch `study/808-jureca-fds677`. Deck sha256 of the fire run:
`0a939330ce246e8599931ded80a063f5edb9bddce2037d912bc82f53fe721632`.
The ten FDS+Evac repeats differ by their seed; the pyFDS-Evac runs use seeds
1 to 10.

## Source

Ministry of Business, Innovation and Employment (2012), *Commentary for
Verification Method C/VM2*, Appendix B, pp. 186-224. Korhonen (2021),
*FDS+Evac Technical Reference and User's Guide*, FDS 6.7.6.
