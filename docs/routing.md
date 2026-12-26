---
title: "Routing in practice"
linkTitle: "Routing in practice"
weight: 10
aliases: [/docs/routing/]
---

> [!NOTE]
> This page shows the routing model at work: its machinery, API and data
> structures. For its definition, parameters and defaults, see
> [Models › Dynamic route rerouting](/models/routing.md).

> Part of [pyFDS-Evac](../README.md).

The pyFDS-Evac routing system implements dynamic, smoke-aware path
planning. Agents evaluate candidate routes against the current hazard
fields and periodically reroute as conditions change. Costs are
recomputed at each reevaluation tick, so the chosen path adapts as
conditions evolve.

> **Which model is running.** Two cost models exist, selected per deck
> with `routing.cost_model`. The **default is `"gate"`**: the route's
> optical depth `K_ave * L` decides which exits stay available and
> orders the survivors, with travel time as tie-break. The historical
> `"additive"` model, in which smoke is a toll per metre, is still
> available. This page covers the machinery both share; the
> gate itself is documented in
> [route-cost-gate.md](route-cost-gate.md).

> **Note:** The cost model supports both smoke and FED (toxic gas)
> terms. FED-based route cost is active when a `fed_model` is
> provided to `run_scenario`; otherwise `fed_rate_sampler` is `None`
> and only smoke influences route ranking.

## Stage graph

Routes are evaluated on a `StageGraph` -- a directed weighted graph
where nodes represent stages (distributions, checkpoints, exits).
The graph is built once at simulation start from the scenario
configuration.

```python
from pyfds_evac.core.route_graph import StageGraph

graph = StageGraph.from_scenario(
    direct_steering_info=stage_info,   # stage_id -> {polygon, stage_type}
    transitions=transitions,           # [{from, to}, ...]
    distributions=distributions,       # optional spawn areas
    walkable_polygon=walkable_polygon, # optional Shapely Polygon
)
```

### Graph construction without a journey

When a scenario defines no `transitions`, the stage graph wires itself by
stage type: spawn areas and crossings reach every crossing and every exit,
exits are terminal, and nothing points back at a spawn area.

An edge from A to B is dropped when a third crossing C lies on the way: the
walkable distance A → C → B is at most 1.05 times A → B
(`route_graph.py`, `_passes_through_another_node`,
`_BETWEENNESS_TOLERANCE` = 0.05). Only crossings block; spawn areas and exits
never do. If pruning would leave a source without an edge, the edge to the
nearest target is kept. Crossings thus define which nodes are neighbours.
Where to draw them is on
[How do I place checkpoints?](howto-place-checkpoints.md).

Crossings are therefore part of the routes, in clear air too. In a deck
without journeys, every run picks each agent's first route on this graph, with or without rerouting
(`scenario.py`, `_assign_initial_exit`), and the agent follows the whole path.
When crossing C has replaced the direct edge from spawn area A to exit B, the
agent walks into C first and then on to B. Between node points the detour is
at most 5 %. A crossing that lies off the walking line keeps the direct edge,
and agents go through it only when that route is cheaper, for example when
smoke lies on the direct one. Without `distributions`, agents are placed over
the whole walkable area; their route starts at their nearest exit's node, so
they walk straight to that exit and pass no crossing.

Explicit `transitions` remain authoritative and skip this path entirely.

### Edge geometry

Edges carry a polyline that follows the corridor geometry computed
by JuPedSim's `RoutingEngine` at graph construction time. Smoke
and FED are sampled along this polyline, not along a straight
centroid-to-centroid ray. Edge weight is the polyline arc length.

When no walkable polygon is provided (e.g. in unit tests), edges
fall back to a straight centroid-to-centroid ray.

### Shortest-path queries

The graph provides Dijkstra-based shortest-path queries to find
reachable exits. When dynamic weights are provided, Dijkstra uses
smoke/FED-adjusted costs instead of static arc lengths:

```python
# All reachable exits with costs and paths
paths = graph.shortest_paths_to_exits(source="dist_1")

# Nearest exit only
result = graph.shortest_exit(source="dist_1")
if result:
    exit_id, cost, path = result
```

## Route cost evaluation

Each candidate route is scored by evaluating its segments (edges)
against current smoke conditions. The cost model combines path
length and smoke exposure (FED terms are supported but not currently
active — see note above).

### Segment evaluation

For each segment (edge between two stages), the system performs
the following steps:

1. Sample the extinction coefficient K along the edge polyline
   and take its mean (see [Line-of-sight extinction](#line-of-sight-extinction)).
2. Compute the smoke-adjusted speed factor from the mean K with the
   linear speed law, using the router's own `alpha`, `beta` and
   `min_speed_factor` (see the [smoke-speed model](/models/smoke-speed.md)).
3. Estimate the travel time from the segment length and reduced
   speed.
4. Optionally, estimate the FED growth along the segment from the
   mean FED rate along the polyline, sampled every `sampling_step_m`
   (extinction on an FDS field is read per grid cell instead), and the
   estimated travel time
   ([#725](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/725)).
   (Active only when a `fed_model` is provided; otherwise
   `fed_rate_sampler` is `None`.)

### Line-of-sight extinction

The mean extinction along an edge is computed from its polyline. On an
FDS extinction field each segment `s` of length `L_s` is read once in
every grid cell it crosses, at points fixed to the grid, as FDS+Evac's
`See_door` does ([#653](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/653)).
The segment is split by subslice; each part is marched along its dominant
axis and sampled at its start, at each value position strictly between
its end cells, and at its end. Where subslices overlap, the first one in
order is read, and a segment crossing meshes of different spacing is read
on each mesh's own grid. Only a field without a grid (a constant or test
field) and a stretch outside every FDS subslice are sampled at evenly
spaced points, both ends included, at most `sampling_step_m` apart. Under
`anticipate` each sample is read at the agent's arrival time there.
`K_bar_s` is the mean of the samples, and the segment means are combined
weighted by length:

```
sigma_bar = sum(L_s * K_bar_s) / sum(L_s)
```

so the result approximates the line integral of K divided by the edge
length and does not depend on where the polyline has its vertices.
Zero-length segments carry no weight. The FED rate of a leg
([#725](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/725)) does
not use the per-cell reading: it is sampled every `sampling_step_m`, so a
plume narrower than the step can show in the extinction and not in the dose.
The worst sample over all
segments is kept as `k_max`. This is the discrete form of the Beer-Lambert
path-integrated mean of
[Boerger et al. (2024)](https://doi.org/10.1016/j.firesaf.2024.104269),
Eq. 8-9; the Beer-Lambert law itself is on
[Extinction coefficient](/fundamentals/extinction.md).

### Arrival-time pricing

The path search (`_generate_candidates`) weights every edge with the
smoke at decision time and finds the shortest path to each exit from the
agent's position. Its first legs are the walks from the agent to each successor of
its origin node and to its current target, weighted by the smoke on each walk
(`_first_hops`); it never routes back through the origin node. With `anticipate` (default `true`, and **independent of
`cost_model`**), every smoke sample on that path is then read at the time
the agent would reach it (`_measure_route`, `_ForesightClock`):

```
t(p) = now + min(s(p) / base_speed_m_per_s, foresight_horizon_s)
```

`s(p)` is the walk from the agent's position to the sample `p`: the walk to
the next node through the walkable area, then the node legs. Without an
agent position it starts at the route's first node. Every leg is sampled
this way, so the cost does not jump when the agent passes a node (#650;
reading each edge at its start did, since the first leg starts where the
agent stands). The sample positions are those of the decision-time
measurement; only their times differ. The FED rate of an edge is read
every `sampling_step_m` (not per grid cell, see
[Line-of-sight extinction](#line-of-sight-extinction)) at the same arrival
times as its extinction, so the leg is charged the mean rate the agent will
meet along it
([#725](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/725)).

The unimpeded `base_speed_m_per_s` is used, not the smoke-reduced speed.
`foresight_horizon_s` defaults to infinity. A time past the earliest last
frame of the extinction and FED slices routing reads is held at that frame,
with one warning per run: there is no record to foresee beyond it (#666). The decision time itself is
not held, so the horizon check on the agent's own samples still applies.

An exit whose measured path is refused (FED, or τ under the gate) is tried on
up to two more loopless shortest paths to it (Yen, `k_shortest_paths`), searched on the
same edge weights and starting walks and measured the same way. The best that
passes becomes the exit's record; with none, the exit keeps its refused record
([#185](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/185)). Where
the first path passes, no further path is searched and nothing changes. On the
world100 decks, where most exits are refused at most ticks, the search adds
wall time: with history off, the median of three interleaved runs on an idle
machine went from 21.0 s to 28.8 s (+38 %) on `world100_stream_east` and from
23.1 s to 34.9 s (+51 %) on `world100_stream_oval`. An alternative that starts
with a stretch already over the τ limit on a path measured before is not
measured, since it would be refused whatever follows; this removes about a fifth
of the alternatives' measurements and changes no result.

### Composite cost

The composite is the additive model's ranking number. It is still
computed and reported under the gate, where it does not rank:

```
composite = effective_length * (1 + w_smoke * K_ave) + w_fed * FED_max
```

where:

- `effective_length` is the route length measured from the agent's own
  position when one is supplied, otherwise the node-to-node path length
- `K_ave` is the length-weighted average extinction along the route
- `FED_max` is the projected cumulative FED at route completion
- `w_smoke` and `w_fed` are configurable weights

Exposure on the part of the first segment the agent has already walked
is credited out of `K_ave` and `FED_max`, because it is already carried
in `current_fed`. For `k_max_route` and `k_leg_max` the first segment is
resampled along the walk from the agent to its next node: the routing
engine's path through the walkable area, or the straight line when no
engine is available, read by the same rule: once per grid cell on an FDS
field, every `sampling_step_m` only without a grid or off the slice.

### What each model ranks on

Both models write a single `rank_cost` field, which ordering, the
exit-switch anchor and the same-exit path test all read:

| model | `rank_cost` | sort key |
|---|---|---|
| `"gate"` | `travel_time_s + w_queue * queue_time_s` | `(rejected, tier, tau, rank_cost, hops)` |
| `"additive"` | `composite_cost` | `(rejected, tier, 0.0, rank_cost, hops)` |

Under the gate the route's optical depth `tau = K_ave * L` leads the sort and
`rank_cost` breaks ties; under the additive model the `tau` slot is a constant
and `rank_cost` decides alone. The `tau` in the key is scaled by
`current_exit_discount` (0.9) for the exit the agent already heads for.

`rank_cost` is still what the exit-switch anchor and the same-exit path test
compare — a travel time under the gate. That the ordering and the anchor read
different quantities is a known defect; see
[route-cost-gate.md](route-cost-gate.md#known-limitations).

`tier` is 0 for every route unless `clean_extinction_threshold > 0` under the
gate, which is not the default; then a route whose smokiest leg is at or below
the threshold takes tier 0 and every other route takes tier 1. See
[the clean-exit tier](route-cost-gate.md#the-clean-exit-tier-off-by-default) for
what it does and why it ships off.

### Route rejection

A route is rejected under any of these conditions:

- `FED_max` exceeds `fed_rejection_threshold` (default 1.0) —
  evaluated per route inside `evaluate_route`. The threshold is the same
  for the current exit and for a rival. (Until the removal of
  `fed_return_margin` in [#187](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/187)
  a rival was held to 0.9 of it.)
- **Gate model only:** the route's optical depth `tau = K_ave * L_eff` exceeds
  `tau_max` (default 6), for the current exit and a rival alike (a rival used to be
  held to `tau_max * tau_return_margin`, 0.8, removed in
  [#187](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/187)). `K_ave` is the length-weighted
  mean over the route's own polyline, and every exit is judged on it — see
  [route-cost-gate.md](route-cost-gate.md#optical-depth-what-it-measures-and-what-it-does-not).
  The rejection reason reads `tau 8.41 > 6.00 (K_ave 0.145 x 58.0 m)`.
- **Additive model only:** **all** of its segments have K ≥
  `visibility_extinction_threshold` **and** at least one other route has at
  least one visible segment — evaluated as a second pass in `rank_routes` after
  all routes are scored. This pass is skipped under the gate, where it was a
  second, hysteresis-free smoke criterion on top of the optical-depth test.

The last condition means a smoky-but-short route is only rejected
when a cleaner alternative exists. If every route is fully obscured,
none are visibility-rejected.

If all routes end up rejected, the least-bad one is promoted as a
fallback so the agent always has a path. It stays rejected, and its reason is prefixed
`fallback: `. A route the agent must flee (FED-lethal under either model; smoke never
qualifies) orders behind every route it need not
flee, and the current exit never holds against such a rival when it is
the one to flee ([#128](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/128)). Among the rest, under the gate the least-bad route is the one with the
lowest undiscounted `tau_route`, then the lowest `rank_cost`, with
`fallback_switch_margin` hysteresis on `tau_route`: the current exit stays
first unless the rival's `tau` is more than that fraction lower ([#458](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/458)). Under the
additive model the same order and hysteresis apply. If the predicted dose of each exit crosses its limit in turn, the agent switches on every reevaluation ([#128](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/128)). A return lockout (`fallback_return_lockout_s`, 10 s, [#458](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/458)) that held a switch straight back between two refused routes was removed in [#187](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/187). It was added while route smoke was sampled at steps that could pass over a narrow plume core, which 0.5.0 reads per grid cell ([#653](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/653)). Audited at `c2c2081f` it bound only on `t_junction` with pre-movement, where it suppressed about 34 fallback switches per run between the two refused routes and delayed about 100 returns per run from within 10 s to 11–12 s; exit shares, FED and RSET were unchanged in every seed at 60 s pre-movement and shifted within seed noise at 30 s, and it was inert on `l_corridor` and `world100`. No behavioural evidence supports a time lockout.

An experimental alternative exists at code level only:
`RouteCostConfig(fallback_rule="hold")`. No scenario key, CLI flag or
GUI control sets it, and the default `"tau"` is the rule above
([#696](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/696)).
Closed and unreachable exits are dropped before ranking, so they never
count as the current route. Under `"hold"`:

- **No current exit among the ranked routes** (the first choice, an exit
  closed on schedule, or one unreachable from where the agent stands):
  `"hold"` acts as `"tau"`. The agent takes the route it need not flee with
  the lowest `tau_route`, then the lowest `rank_cost`.
- **Current route and rival both must be fled** (both FED-lethal):
  `"hold"` keeps the current exit,
  whatever their τ. `"tau"` switches when the rival's τ is more than the
  20 % margin lower.
- **Current route must be fled, the rival need not be:** the agent switches
  under both rules (#128).
- **Rival must be fled, the current route need not be:** the agent holds
  under both rules.
- **Two refused routes of the same kind otherwise:** `"hold"` never
  switches.

`"hold"` keeps the agent on its route between refused routes whatever
the smoke, until the current route crosses the FED limit and a rival does
not ([#750](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/750), [#751](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/751)).

`fallback_switch_margin` then has no
effect. On `t_junction` (`fire_2MW_PVC_796`, R arm of
[Evacuation with and without the fire](howto-with-without-fire.md), seeds
4–23 with no pre-movement and 4–13 at 30 and 60 s, at `efee66e3`) the two
rules give the following. Each cell lists the agents to exit A, median
[min, max] over seeds; the median of the largest max FED; and the
fallback exit changes per run, median (max).

| Pre-movement | `"tau"` | `"hold"` |
|---|---|---|
| 0 s | 94 [86, 99] %; 0.037; 6 (14) | 100 [100, 100] %; 0.009; 0 (0) |
| 30 s | 3 [1, 4] %; 0.170; 101 (104) | 100 [100, 100] %; 0.139; 0 (0) |
| 60 s | 2 [1, 5] %; 0.271; 103.5 (107) | 100 [100, 100] %; 0.268; 0 (0); 6 agents of 10 runs inside at 270 s |

Paired over seeds, the default rule has the higher largest max FED at 30 s
(mean +0.033, p = 0.002) and a 15.4 s earlier 95th person out (p = 0.039,
weak evidence);
at 60 s the dose does not differ (+0.013, p = 0.27) and the 95th person
leaves 58.0 s earlier (p = 0.002). The fallback exit changes are the
`fallback` rows of the route history.

This is one deck and one fire, and the evidence that people keep going
once they are in smoke is expert judgement. A user setting waits for
measurements on `l_corridor`, `world100` and Schroeder 2015.

Rejections are never remembered. Each tick re-decides from the current
field, which is what lets the optical-depth criterion relax as an agent
closes on an exit — the distance in `tau` is the distance that remains.

### Configuration

`RouteCostConfig` controls all cost evaluation parameters. Most fields are
also readable from a scenario's `routing` block via
`RouteCostConfig.from_routing_params`. The defaults are on the
[routing model](/models/routing.md#parameters) page, and the full JSON key
table is in [route-cost-gate.md](route-cost-gate.md#configuration).

```python
from pyfds_evac.core.route_graph import RouteCostConfig

# Fields not passed keep their defaults (see the routing model page).
config = RouteCostConfig(
    cost_model="gate",  # "gate" (default) or "additive"
    w_queue=0.03,       # override: turn the congestion term on (default off)
)
```

`alpha`, `beta` and `min_speed_factor` are the router's copy of the linear
speed law, used only to estimate travel time; their defaults are on the
[routing model](/models/routing.md#parameters) page.

`exit_switch_anchor` (0.9) is a `routing` key too. The additive model's
smoke must-flee line, `impassable_extinction_threshold` (3.0), was removed in
0.7.0 ([#835](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/835)):
a scenario that sets it stops at load.

`w_smoke` and `w_fed` **no longer reach route choice under the gate.**
Since `0d9bf79` a gate run weights each Dijkstra edge by its own optical
depth, `k_avg * length` (plus a `1e-6 * length` floor that keeps a
clear-air graph from collapsing to all-zero weights). The composite is
still computed and reported; it does not rank, and it no longer picks
the path either. Under `"additive"` both weights are active as before.

### Congestion-aware routing

When `w_queue > 0`, an exit-congestion term enters the ranking. Under
the additive model it is converted to distance and added to the
composite:

```
queue_time     = N_ahead / capacity
queue_distance = base_speed_m_per_s * queue_time
composite = path_length * (1 + w_smoke * K_ave)
          + w_fed * FED_max
          + w_queue * queue_distance
```

Under the gate the ranking number is a time, so the delay is added as a
time instead — `rank_cost = travel_time_s + w_queue * queue_time_s`.
Opting into congestion-aware routing therefore works under both models,
but `w_queue` is not the same quantity in the two: the additive form
carries the extra `base_speed_m_per_s` factor.

where:

- `N_ahead` is the number of agents currently targeting that exit that are
  strictly closer to the exit's centroid (straight line) than the agent being
  ranked, the agent itself excluded. It is counted from the agent positions of
  the reroute pass, and an agent that switches earlier in the same pass is
  counted at its new exit. The agent at the head of a queue pays nothing for
  it; the agent at the back pays for everyone ahead. `exit_count` in the route
  cost history stays the global tally and `exit_queue_ahead` is `N_ahead`
- `capacity` is the exit's `capacity_agents_per_s` (default 1.3)
- `base_speed_m_per_s` converts queueing delay (seconds) into
  distance-equivalent cost (metres) so all terms share the same
  unit space

The queue term is applied at route-level ranking (Phase 3) only,
not in Dijkstra edge weights, because it is a per-exit constant
that cannot change which path is selected to a given exit.

**Congestion-aware routing is off by default** (`w_queue = 0`); set it in a
scenario's `routing` block to switch it on.

#### Why it is opt-in, and what 0.024 means

The term is `w_queue * v0 * N_ahead / c`, where `v0` is the
`base_speed_m_per_s` conversion constant (not any agent's desired speed) and
`c` is the exit's `capacity_agents_per_s`, falling back to
`default_exit_capacity`. `N_ahead / c` is the time the agent waits for the
agents in front of it, so under the gate `w_queue = 1` means one second of
queue per second of walking. This is the FDS+Evac counterpart, which counts
the agents that target the door and are closer to it than the agent
(`FAC_DOOR_QUEUE`; see [Coming from FDS+Evac](coming-from-fds-evac.md)). With
both constants at their 1.3 defaults the additive penalty is
`w_queue * N_ahead` metres.

`N_ahead` is still of the order of the crowd: the last of `N` agents has
`N - 1` ahead. It does not remove the dependence on the crowd size, and it has
no perception in it: an agent far from a door still counts nearly everyone at
that door, because nearly everyone is closer. What it gives is a meaning
(the agent's own wait) in place of a per-population factor, and a charge that
depends on where the agent stands. The old form, a global tally of every agent
targeting the exit with the deciding agent included, charged the head of a
queue for the whole queue, so who diverted was set by the order of evaluation
and not by position. On the T-junction deck with 100 agents (`w_queue = 1`,
seeds 1–3), re-pricing the logged congestion switches with `N_ahead` removes
36 of 134 (27 %), a one-step re-score without feedback on later counts; some
of the agents that switched had nobody ahead at the exit.

With the old global form the penalty at `w_queue = 1.0` and `w_queue = 0.03` was

| N | `w_queue = 1.0` | `w_queue = 0.03` |
|---|---|---|
| 25 | 25 m | 0.8 m |
| 50 | 50 m | 1.5 m |
| 333 | 333 m | 10 m |

and `N_ahead` is bounded by the same `N`, so the table is the bound: no
constant is right at more than one crowd size. 1.0 puts up to 333 m on a door
at Station scale; the 0.03 that fixes that is inert in an ordinary room. So
the library ships no congestion weight at all, and the calibrated value lives
with the deck it was calibrated on.

**Limitations.** The distance is straight, so it is only meaningful where the
agents and the exit share one open area. An agent in the next room can be
closer to an exit than an agent that is walking to it, and then it counts as
ahead. FDS+Evac has the same limit and hides it behind its visible-door tier;
pyFDS-Evac ranks every exit in one list and has no such gate, no semicircle cap
on the count and no width-based capacity (the capacity is a flat
`default_exit_capacity` unless the exit sets one).

**`assets/station_fahy` and `assets/station_nist` ship `w_queue = 0` (the
Station V0 configs). 0.024, the value this section is about, is the labelled
sensitivity `build_scenario.py --w-queue 0.024 --out DIR`. It was fitted under
the additive model on an older geometry; at 0.5.0 it gives a front-door share
of 34.8 % against Fahy's 52.9 %, so it no longer reproduces Fahy's split.**
Since the V0 configs, a rerun of the sweep below also carries the front-door
closure at 86 s, the pre-movement bands and the 250 s horizon, so it is not
comparable with the numbers in this section. The 0.03
below was swept against a geometry whose doorways were narrower than the
building's; when the doorways were opened to their clear width the same sweep
scored 0.03 at 50.2 % and 0.024 at 53.0 % (seeds 420–422) against Fahy's 52.9 %.
The reasoning in this section is unchanged — only the fitted number moved.
Rerun at `8bda7f7`, under the gate and with per-agent draws seeded from the
spawn key, the same sweep scores 0.03 at 31.4 % and 0.024 at 33.4 % (31.6 % and
34.1 % on main at `7a3617d`): the deck no longer reproduces Fahy's split, and
has not been re-fitted. With the opening exit ranked from each agent's position
(#350), the sweep scores 0.03 at 33.0 % and 0.024 at 34.8 % (32.6 % and 35.0 %
on main at `81726ea`), within the spread between seeds. With every exit priced
from the agent's position (#451; `2a94a8da`, the head of its branch, not on
main) it scores 0.03 at 33.2 % and 0.024
at 34.7 %, run for run the same as main at `22beb01c`: the deck has no fire.
At `c619a046` (0.5.0) the sweep
(`scripts/sweep_queue_weight.py --weights 0.024 0.03 --seeds 420 421 422`)
scores 0.024 at 34.8 % (34.2–35.2 %, row deviation 22.2 %) and 0.03 at
32.8 % (31.5–33.4 %, 23.2 %); one agent never reached a door in 3 of the 6
runs. The 0.5.0 changes leave the share within the spread between seeds.

**Two further caveats on that number.** The sweep was run under the additive
composite, where `w_queue` multiplies a *distance*
(`w_queue * base_speed_m_per_s * queue_time`). Under the default gate model it
multiplies a *time* (`w_queue * queue_time_s`, against travel time), which is a
different quantity, and no deck pins `cost_model` — so the Station deck now runs
under the gate with a weight fitted under the additive model. It has not been
re-fitted there.

#### Provenance of the Station's queue weight

The pre-registered coupled Station study is on the
[Station study](/docs/study-station.md) page.

Calibrated, not conventional. The table below is the original sweep, which
selected 0.03, measured with the global tally `N` (the count of agents ahead
was introduced later; see above); see the caveats above for why the deck shipped 0.024, why it
now ships 0, and why neither value has been re-fitted under the gate cost
model. The sweep
overrides whatever `w_queue` the deck ships.
`scripts/sweep_queue_weight.py` sweeps the
weight on `assets/station_fahy` with rerouting on, three seeds per
point, and scores each run with that asset's own `validate.py`. The
front-door share falls monotonically with `w_queue`:

| `w_queue` | front-door share | mean row deviation |
|---|---|---|
| 0 | 65.9 % | 18.2 % |
| **0.03** | **53.3 %** | **17.9 %** |
| 0.05 | 48.4 % | 18.0 % |
| 0.1 | 44.9 % | 18.9 % |
| 1.0 | 22.9 % | 21.8 % |

Fahy, Proulx & Flynn measured 52.9 % of door users at the front door,
so on that geometry and under the additive cost model `w_queue = 0.03`
reproduced the Station's aggregate exit split and the previous default
of `1.0` did not. It no longer does: on the current deck and under the
gate it gives about 33 % (see the reruns above). In the pre-registered
Station study, with the front door closing at 86 s, the 0.024 row scored
a front-door share of 33 % ([Station study](study-station.md)). The mean
per-row deviation is
also lower, but it is nearly flat across 0.02–0.05 (17.1–18.0 %) while
the front-door share swings 58.1 % → 48.4 %, so the row structure
confirms that low weights beat 1.0 without discriminating 0.03 within
that band. The value is fixed by the aggregate target alone.

**This calibration holds at one crowd size.** Fitted with the global tally,
the term was `w_queue * v0 * N / c` (`v0`, `c` as above), so its magnitude
relative to the path-length differences it competes with grows linearly
with the population: 0.03 was fitted at the Station's 333 agents, and
a scenario an order of magnitude smaller wants a correspondingly larger
weight to express the same preference. `N_ahead` is of the same order (the last
agent of `N` sees `N - 1`), so the scale dependence stays, and the fitted
number belongs to the global form and has not been refitted for `N_ahead`.

Exit capacity can be configured per exit in the scenario config:

```json
{
  "exits": {
    "exit_1": {
      "capacity_agents_per_s": 2.5
    }
  }
}
```

When not specified, the default from
`RouteCostConfig.default_exit_capacity` (1.3 agents/s) is used.

This approach is inspired by the game-theoretic exit selection
model of Ehtamo et al. (2010), where each agent minimises
estimated evacuation time (queueing + walking). The staggered
reevaluation schedule provides natural convergence to Nash
equilibrium without explicit iteration.

## Dynamic rerouting

During simulation, agents periodically reevaluate their routes and
switch to lower-cost exits when conditions change.

### Reevaluation scheduling

Each agent has a personal time offset derived from its spawn order so
that not all agents reevaluate on the same timestep:

```
offset = ((spawn_index + 1) % steps_per_interval) * dt_s
```

`spawn_index` counts the agents spawned from the same origin (the agents
placed at t = 0, or one flow source) from 0, so the offsets of one origin are
spread evenly. Agents of different origins can share an offset.

An agent fires its **first** evaluation once `current_time >= offset`,
then fires again every `reevaluation_interval_s` thereafter. With a
10-second interval and 100 agents the load is spread uniformly across
the interval.

Interval updates (re-evaluation, smoke, FED) are checked once per time step,
so each interval can stretch by up to one step (#927).

### Rerouting decision flow

`evaluate_and_reroute` runs once per agent per reevaluation tick. It
answers three questions in turn: which routes are available, which one is
preferred, and whether the agent should change.

```mermaid
flowchart TD
    A("Resolve source, one candidate path per reachable exit") --> B("Measure length, time, FED and smoke")
    B --> C("Any route not rejected?")
    C -->|Yes| D("Rank the routes")
    C -->|No| E("Fallback: least-bad rejected route")
    D --> F("Apply switching policy")
    E --> F
    F --> G("Change justified?")
    G -->|Yes| H("Reroute and record the reason")
    G -->|No| I("Keep the active route")
    classDef step fill:#e3f0fb,stroke:#c6dcf0,color:#0b4f8a,font-weight:bold
    classDef ask fill:#f4f9fe,stroke:#c6dcf0,stroke-dasharray:4 3,color:#0b4f8a,font-weight:bold
    class A,B,D,E,F,H,I step
    class C,G ask
    linkStyle default stroke:#8a9bb0,stroke-width:1.5px
```

The flow also ends early in three cases: a source that is not in the graph
skips the tick, a best route that is still hard-rejected is not adopted, and a
discovery agent with no known exit explores or wanders instead (see below).

| Step | Gate (default) | Additive |
|---|---|---|
| **Source** | `current_origin`, else `current_target_stage`; a source outside the graph skips the tick | same |
| **Candidates** | Dijkstra over the agent's known subgraph on each edge's optical depth at decision time (`k_avg` × length + 1e-6 × length), started at the agent's position: the first legs are the walks to the source's successors and to the current target, each weighted on its own smoke, and no edge back into the source is taken (not when the source is an exit or without a position); the shortest path per exit, and up to two more to an exit whose path is refused, the best that passes kept ([#185](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/185)); the current exit's entry is replaced by the walked path when that path orders ahead | Dijkstra on each edge's share of the composite at decision time (length × (1 + `w_smoke` × `k_avg`) + `w_fed` × FED growth), started at the agent's position as for the gate; paths per exit as for the gate; the walked path as for the gate |
| **Rejection** | FED over the threshold then τ over `tau_max`; both are tested, and a route over both reports the τ reason; must-flee reads `violation_kinds`, not the reason ([#128](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/128)) | FED as for the gate, no τ test; then, when at least one route not yet rejected has a visible segment, every other such route with no visible segment is rejected as `all segments non-visible` while staying feasible |
| **Ranking** | not rejected first, then tier (clean before smoky, only with `clean_extinction_threshold` > 0; the current exit's limit is divided by `clean_exit_margin`), then τ (× `current_exit_discount` for the current exit), then `rank_cost` (travel time + queue time × `w_queue`), then hops; ties keep candidate order | not rejected first, then `rank_cost` (the composite), then hops; no tier and no τ |
| **Fallback** | when every route is rejected: re-sorted by must-flee (last), then raw τ, then `rank_cost`; a must-flee current exit never holds against a rival it need not flee, nor a rival to flee displace one it need not; the current exit goes first unless the winner's τ is below the current exit's × (1 − `fallback_switch_margin`) and differs from it by more than 1e-9; the first route is promoted, stays rejected and gets a `fallback: ` reason, its `feasible` unchanged | same |
| **Switch, same exit** | for an agent that is not idle: the walked path is re-measured, and the agent is rerouted if the new path's `rank_cost` is below the walked path's, or if the walked path is rejected and the new one is feasible and not rejected, or is the fallback's promoted route (`better_path`); otherwise, or if rerouting fails, it keeps walking, and the recorded path is updated either way | same |
| **Switch, other exit** | the candidates ranked above the current exit are tried in order and the first the anchor accepts is taken; a rejected pick that is not a fallback ends the tick. The anchor accepts when the old exit was not ranked, or when it must be fled (a FED rejection; no smoke rejection qualifies). Next, between two refused routes the rival needs a τ strictly below the current exit's × (1 − `fallback_switch_margin`), more than 1e-9 apart, and nothing else decides: no clean bypass, no time anchor. For the remaining pairs the anchor accepts a clean rival when the current exit is not; otherwise an infeasible rival needs `rank_cost` < old × `exit_switch_anchor`; a feasible one is accepted if its τ is lower by more than `tau_max` × `tau_deadband`, refused if higher by more, and between those needs the same `rank_cost` ratio | only the top-ranked route is tried; the anchor accepts when the old exit was not ranked, or when it must be fled (a FED rejection), and under the same rule between two refused routes, else needs `rank_cost` < old × `exit_switch_anchor` |
| **Applied** | `path_choices` rewritten along the new path, the agent retargeted to the stage after the one it last left when the new path passes that stage (the route is walked as it was priced, #445), else to its first unvisited stage, the exit and path recorded, a `RouteSwitch` recorded; if rerouting fails no `RouteSwitch` is recorded | same |

In `pyfds_evac/core/route_graph.py` the two columns are `GatePolicy` and
`AdditivePolicy`, and each row is one function:

| Step | Function |
|---|---|
| **Candidates** | `_generate_candidates`, weighting edges with the policy's `edge_weight`; the first legs are `_first_hops`; the walked path, rebuilt each evaluation by `_active_path`, is applied in `rank_routes` (`current_path`) |
| **Rejection** | `_measure_route`, then `_assess_measurements` with the policy's `feasibility`; the K_vis pass is `apply_candidate_set_rules` |
| **Ranking** | the policy's `order_key` on the policy's `rank_cost` |
| **Fallback** | `_apply_fallback`; `_is_fallback` tells the route it promoted |
| **Switch, same exit** | `_decide_same_exit`, comparing against the walked path from `_active_path`; the route state keeps the `recorded_path` |
| **Switch, other exit** | `_select_candidate`, then `_decide_exit_change`; the anchor is `_anchor_allows`; the agent's exit is read once per evaluation into `_ExitReference` (the ranking, anchor and counted exits); must-flee is `_must_flee_rejection` (a FED violation); the switch reason comes from the policy's `switch_hazard_label`, and is `congestion` when the switch would not clear the anchor with the policy's `queue_term` removed (`_clears_without`); the margins they apply are listed in `_SWITCH_MARGINS` |
| **Applied** | `_apply_decision` |

The explore and wander decisions are made by `_decide_explore`.

Six rules resist switching at different points. `_SWITCH_MARGINS` in
`route_graph.py` lists each with its owner, FDS+Evac counterpart and consumers.
Every rule with a parameter is a `routing` key; the ranges are on
[Models › Routing › Parameters](/models/routing.md#parameters):

| Rule | `routing` key | FDS+Evac counterpart |
|---|---|---|
| `fallback_switch_margin` | yes | none |
| `tau_deadband` | yes | none |
| `default_exit_anchoring` (#743) | no (no parameter) | none |
| `current_exit_discount` | yes | `FAC_DOOR_OLD2` |
| `exit_switch_anchor` | yes (`RerouteConfig.exit_switch_anchor` overrides it) | `FAC_DOOR_WAIT` (the same rule under additive; can differ under the gate, which orders on τ first) |
| `clean_exit_margin` | yes | `FAC_DOOR_OLD` |

Their consolidation is
[#187](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/187). The
anchor's baseline is the better of the best path to the current exit from the
agent's position and the path the agent walks, by the policy's ordering
([#186](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/186), resolved by
[#451](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/451)).

When `rank_routes` returns nothing at all — a discovery agent whose
known subgraph holds no exit — the agent is sent toward the nearest
unexplored frontier node instead of standing still (`explore`), or
patrols known nodes when its knowledge is exhausted (`wander`).

### When a switch is triggered

An exit switch is recorded when **all four** conditions hold:

1. The agent's reevaluation tick fires (staggered offset + interval).
2. `rank_routes` finds a best route that is not hard-rejected.
3. That best route leads to a **different exit** than the current one,
   or the agent is idle (an idle agent is routed even to its current exit).
4. It clears the exit-switch anchor, or qualifies for one of the anchor
   bypasses (old exit FED-lethal, or under additive impassably smoky; under the gate also a
   clean rival while the current exit is not, or a feasible rival whose τ is
   lower by more than `tau_max` × `tau_deadband`).

No switch is recorded when:

- The agent has not yet reached its offset time.
- The source node is missing from the graph (e.g., agent is in a stage not included in the routing graph).
- All routes are hard-rejected and none was promoted as a fallback.
- The anchor holds the agent on its current exit, or on its open default
  exit while it follows its default route.
- The best route leads to the same exit and the agent is not idle —
  though the path to it may still be rewritten, which is recorded as
  `better_path`.

### Route switch reasons

Each `RouteSwitch` record includes a `reason` field:

| Reason          | Condition                                                        |
|-----------------|------------------------------------------------------------------|
| `initial`       | Agent had no previous exit assignment, or it follows its default route and takes its default exit or the default exit is not open |
| `default_route` | The agent follows its default route, the journey or the nearest exit on foot ([#610](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/610)): at spawn, or when the agent's known exits are all closed or unreachable |
| `allocation_preference` | At spawn, a rival exit replaced the exit the agent's journey allocated: it costs less than `exit_switch_anchor` times the allocated route or is clear of smoke that the allocated route is not, or the allocated exit is closed or unknown to the agent (`"allocation": "preference"`, the default) |
| `fed_reroute`   | A different exit: the route to the old exit is over the FED limit (whatever else refuses it), or (`additive`) the dose term contributes to a switch the hazard terms are needed for |
| `smoke_reroute` | A different exit: the route to the old exit is refused on smoke alone (τ, or non-visible under `additive`); under `gate` the new route is clean where the old one is not, lower in τ by more than the deadband, or would not clear the anchor with clear-air travel times; under `additive` the switch needs the smoke term and not the dose term |
| `exit_closed`   | The exit the agent walks to has closed on its schedule; the best open exit it knows, also when that route is a gate fallback |
| `exit_opened`   | A different exit, closed at the agent's previous evaluation |
| `learned_exit`  | A different exit, not in the agent's cognitive map at its previous evaluation |
| `congestion`    | A different exit; the switch would not clear the anchor without the queue term |
| `shorter_path`  | A different exit; time (`gate`) or length (`additive`) alone clears the anchor |
| `exit_unreachable` | A different exit; the old exit has no route from where the agent stands, such as a default exit outside the agent's map |
| `resume`        | An idle agent is routed to the exit it already holds |
| `fallback`      | Best route was promoted as fallback (all routes rejected)       |
| `better_path`   | Same exit, but a path strictly cheaper on `rank_cost`, or a feasible path replacing a rejected walked one |
| `explore`       | No exit known yet; heading to the nearest unexplored frontier    |
| `wander`        | Knowledge exhausted; patrolling known nodes                      |
| `return`        | No exit known; walking back over known legs to a node with a known exit (`no_known_exit: "return"`) |
| `stay`          | No exit known; standing until one becomes known (`no_known_exit: "stay"`) |

For a change of exit the first of these that applies names the cause:
`default_route`, `exit_closed`, `fallback`, `initial`, `fed_reroute`,
`smoke_reroute`, `exit_opened`, `learned_exit`, `congestion`,
`shorter_path`. When the exit the agent walks to has closed
(`closed_after_s` passed), the switch is `exit_closed` even onto a gate
fallback route (the decision is still a fallback; with rerouting on, the
route cost history shows it), unless the agent knows no open exit and takes
the default route. Either way `old_exit` is the closed exit, also for an
agent that was following its default route. An exit that has not opened yet
never gives `exit_closed`: it was never the agent's exit, so its first open
exit is `initial` with an empty `old_exit`
([#395](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/395)). A route to the
old exit that is refused gives `fed_reroute` when its predicted dose is over
the limit, else `smoke_reroute`. With no route to the old exit, and for an
idle agent routed to its own exit, `exit_opened` and `learned_exit` still
come first, then `exit_unreachable` or `resume`. An agent that leaves its
default route for another exit while the default exit is open leaves that
exit: `old_exit` is the default exit and the reason is one of the above
([#743](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/743)).

A cost term is credited when the switch would not clear the anchor without
it; the anchor is strict, so a cost of exactly the old cost times
`exit_switch_anchor` does not clear. Under `gate` the smoke test also
compares clear-air travel times (queue term kept): a switch that a slowed old
route alone makes quicker is `smoke_reroute`. Under `additive` the dose and
smoke terms are first removed together: if the switch still clears, neither is
credited. If it does not, the dose is credited (`fed_reroute`) when the dose
term alone suffices or the switch fails without it, else the smoke
(`smoke_reroute`); so two redundant hazards credit the dose. The dose term
here is `w_fed` times the dose each route adds, not its `FED_max`: the dose
already taken is the same on both routes, and under the ratio anchor
removing it would hide a switch the added dose made. `learned_exit`
compares with the agent's map at its previous evaluation, or at spawn before
the first. The order of `SWITCH_REASONS` is not this precedence.
The label is read from the routes already priced and does not change the
decision. `RouteSwitch` and `SWITCH_REASONS` in `route_graph.py` list the same
values.

### Segment caching

Route evaluation supports an optional `cached_segments` dictionary.
When provided, segment costs are cached by `(source, target)` key and
reused across route evaluations within the same timestep. This avoids
redundant extinction sampling when multiple candidate routes share
segments. Under `anticipate` the same edge on two routes is priced at
two different arrival times, so the route measurement (`_measure_route`)
keys on `(source, target, arrival_time_s, limit)`, the exact time the agent
reaches the edge and the latest time any sample may be read at,
`min(now + foresight_horizon_s, max(now, last FDS frame))`. Every sample on
the edge is read at a time fixed by those two (#650), so an entry is what a
fresh measurement would give. A run uses one cache per decision time: the
reroute pass clears it each pass and the opening choice of the agents placed
at t = 0 shares one; a flow spawn ranks without it. The path search keeps
the `(source, target)` key, since it prices every edge at decision time. The walks from the agent
to the first nodes of its routes are deliberately not cached there: they belong
to one agent's position, and the cache is shared across agents in a pass. They
are cached per agent and call instead (`_first_leg`).

```python
cache: dict[SegmentCacheKey, SegmentCost] = {}
ranked = rank_routes(
    graph, source, time_s, current_fed,
    extinction_sampler, fed_rate_sampler, config,
    cached_segments=cache,
)
```

The rate a route reads from the FED model is remembered for the run
(`routing.fed_rate_memo`, default `true`): a read at a point is stored under
the nearest frame of every gas slice the model samples, and a later read at
the same point whose arrival time falls in the same frames returns the
stored rate. The value is what a fresh read gives, since a point's value
depends on frame and point alone ([#239](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/239)),
so the switch changes run time, not results; the per-step dose does not
use it. Past the FDS output a memoised read raises or holds the last frame
as an unmemoised one does when the gas slices end together; a slice
that ends earlier than CO, CO2 and O2 is checked on every read, so a
point outside the slices can raise sooner. The memo holds at most 262,144 entries and
starts over when full; the run logs `FED-rate memo: <hits> hits, <misses>
misses, <clears> clears` at debug level. `false` reads the model on every
route evaluation, for timing comparisons ([#243](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/243)).

## Data structures

The routing module uses two main data structures for cost reporting.

### `SegmentCost`

Cost breakdown for one edge of a route:

| Field           | Type    | Description                             |
|-----------------|---------|-----------------------------------------|
| `source`        | `str`   | Source stage ID                         |
| `target`        | `str`   | Target stage ID                         |
| `length_m`      | `float` | Segment length (polyline arc length)     |
| `k_avg`         | `float` | Mean extinction along the segment       |
| `speed_factor`  | `float` | Speed multiplier from smoke law         |
| `travel_time_s` | `float` | Estimated travel time                   |
| `fed_growth`    | `float` | Estimated FED increase                  |
| `visible`       | `bool`  | Whether `k_avg` is below `visibility_extinction_threshold` |
| `k_max`         | `float` | Worst extinction sampled on the segment |
| `arrival_time_s`| `float` | Time the agent would reach the segment's start; its FED rate is read then (see anticipation) |

### `RouteCost`

Full cost evaluation for one candidate route:

| Field              | Type                | Description                       |
|--------------------|---------------------|-----------------------------------|
| `exit_id`          | `str`               | Target exit stage ID              |
| `path`             | `list[str]`         | Stage IDs from source to exit     |
| `path_length_m`    | `float`             | Total path length                 |
| `k_ave_route`      | `float`             | Length-weighted mean extinction    |
| `travel_time_s`    | `float`             | Total estimated travel time       |
| `fed_max_route`    | `float`             | Projected cumulative FED          |
| `composite_cost`   | `float`             | Additive cost; reported but not ranking under the gate |
| `rank_cost`        | `float`             | The number ordering, the anchor and the same-exit test read |
| `segments`         | `list[SegmentCost]` | Per-segment breakdowns            |
| `queue_time_s`     | `float`             | Estimated queueing time at exit   |
| `k_max_route`      | `float`             | Worst extinction anywhere on the route. Reported only |
| `tau_route`        | `float`             | Route optical depth `k_ave_route * effective_length` (gate). Refuses the route, orders the survivors, and orders the all-refused fallback |
| `k_leg_max`        | `float`             | Extinction of the route's smokiest leg, each leg taken as its own mean. Decides clean-exit membership |
| `clean`            | `bool`             | Whether `k_leg_max` is within the clean-exit limit. Always `False` at the default `clean_extinction_threshold = 0.0` |
| `feasible`         | `bool`              | Optical depth and dose both allow the route (gate) |
| `rejected`         | `bool`              | Whether route was rejected        |
| `rejection_reason` | `str \| None`       | Reason for rejection; `fallback: ` prefix on the fallback-promoted route, which stays rejected |
| `violation_kinds`  | `tuple[str, ...]`   | Limits the route breaks, in recorded order: `"fed"`, `"tau"`, `"all_segments_non_visible"`; kept on the fallback-promoted route. Must-flee reads these ([#128](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/128)) |

`rank_cost`, `k_max_route`, `tau_route`, `k_leg_max`, `clean` and `feasible` are
all written to the route-cost CSV (`run.py --output-route-cost-history`), so the
gate's decisions can be audited from its own output. `composite_cost` is
deliberately not enough on its own: it does not rank under the gate, and the
quantity that does is `tau_route`.

## References

- [route-cost-gate.md](route-cost-gate.md) -- the gate model: the
  optical-depth criterion, the ordering, the fallback, the full `routing`
  key table, and known limitations.
- [gate-model-review-notes.md](gate-model-review-notes.md) -- provenance
  against `materials/evac.f90` and the open questions.
- [FDS+Evac](https://github.com/firemodels/fds/tree/c9da70d7a/Source) Technical Reference and User's Guide
  -- Korhonen (2021). Smoke-interaction model (Section 3.4).
- [Routing model](/models/routing.md) -- defaults and deviations from the
  literature; the published laws are on
  [Extinction coefficient](/fundamentals/extinction.md) and
  [Visibility through smoke](/fundamentals/visibility.md).
- [Boerger et al. (2024)](https://doi.org/10.1016/j.firesaf.2024.104269)
  -- Beer-Lambert integrated extinction along line of sight (Eq. 8-9),
  waypoint-based visibility maps. Fire Safety Journal 150:104269.
- [Schroder et al. (2020)](https://doi.org/10.1016/j.firesaf.2020.103154) --
  A map representation of the ASET-RSET concept. Fire Safety Journal.
- Ehtamo, H., Heliövaara, S., Korhonen, T. & Hostikka, S. (2010).
  Game theoretic best-response dynamics for evacuees' exit selection.
  *Advances in Complex Systems*, 13(1), 113–134.
