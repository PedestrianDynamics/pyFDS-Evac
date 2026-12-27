---
title: "Scenario JSON"
weight: 8
---

A scenario is a `config.json` plus a `geometry.wkt` walkable area, in a
directory or a ZIP. This page lists the JSON keys that change a result, with
their defaults. The meaning of the model parameters is on the
[Models](/models/_index.md) pages; this page links there rather than repeating
the equations.

The keys are read by `load_scenario` and the JuPedSim set-up in
`simulation_init.py`. A key that is not listed here is either layout data for
[JuPedSim Web](https://app.jupedsim.org) (`config.ui_state`) or not read by
the run.

## Where scenario files come from

Scenario files are drawn in [JuPedSim Web](https://app.jupedsim.org) and
exported as a ZIP, or copied from an example and edited. The app does not
write the pyFDS-Evac keys (`routing`, exit schedules, `familiarity`, the
sign's `max_distance`); add them by hand after the last export.
[Create a scenario](howto-create-scenario.md) shows the three routes and how to
check the result.

## Top-level structure

```text
{
  "config": { "simulation_settings": { "simulationParams": {…}, "baseSeed": … } },
  "exits":         { "<id>": {…} },
  "distributions": { "<id>": { "coordinates": […], "parameters": {…}, "journey_weights": […] } },
  "checkpoints":   { "<id>": {…} },
  "waypoints":     { "<id>": {…} },
  "zones":         { "<id>": {…} },
  "journeys_v2":   [ { "id": …, "sequence": […] } ],
  "routing":       {…}
}
```

`waypoints` carry signs only. The older journey keys (`journeys`,
`transitions`, `waypoint_routing`) are still read; see
[Old format (still read)](#old-format-still-read).

## Journeys: `journeys_v2`

`journeys_v2` is the journey format of JuPedSim Web and of pyFDS-Evac
([#900](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/900)).
A scenario written by pyFDS-Evac opens in the app, and a scenario drawn in the
app runs here with its journeys as the agents' starting routes. The file
format is shared; how the agents walk (route choice, rerouting, smoke, FED) is pyFDS-Evac's own.

```json
"journeys_v2": [
  {"id": "journey-a", "name": "Via the corridor", "color": "#4e79a7",
   "sequence": ["jps-checkpoints_0", "jps-exits_0"]}
],
"distributions": {
  "jps-distributions_0": {
    "coordinates": [[0, 0], [4, 0], [4, 4], [0, 4]],
    "parameters": {"number": 20},
    "journey_weights": [{"journey_id": "journey-a", "weight": 100}]
  }
}
```

| Key | Where | Default | Effect |
|---|---|---|---|
| `id`, `name`, `color` | `journeys_v2[]` | `id` required | `id` is what `journey_weights` names. `name` and `color` are for the app. |
| `sequence` | `journeys_v2[]` | required | Checkpoint and exit ids in walking order, without the start area. Each id may occur once: for a second visit, add a checkpoint with the same coordinates and another id. An exit can only be the last stage. A journey that breaks these rules or names an unknown id stops the load with a `ValueError` if a start area uses it. An entry without an `id` or with an empty `sequence` is ignored. |
| `journey_weights[].journey_id`, `.weight` | `distributions.<id>` | none | The journeys a start area uses and their weights. The weights of one start area are normalised to shares. A weight for a journey that `journeys_v2` does not define stops the load with a `ValueError`; an entry without a positive weight is skipped. |
| `loop` | `journeys_v2[]` | `false` | pyFDS-Evac key, unknown to the app. With `true`, the sequence repeats: after its last stage the agent walks back to the first and goes on. Use it for a patrol that never ends. |
| `allocation` | `journeys_v2[]` | `"preference"` | See [`allocation`](#journeys-allocation). |

**Weights.** A start area's agents are split over its journeys at spawn by
exact counts, not by random draws: each journey gets its rounded share and the
last one takes the rest. A weight that cannot be read as a number, or is 0 or less, is
skipped. A start area with no usable weight, and a start area without
`journey_weights`, has no journey: at spawn its agents walk to the nearest
exit by walking distance.

The weights set each agent's starting journey and the split of the counts at
spawn. With rerouting on, the default of `run.py`, an agent leaves its
journey's exit for a clearly cheaper one, so the shares need not carry over to
the exits taken. `"allocation": "hard"` keeps them, and so does
`--no-enable-rerouting`, unless an exit is closed or unknown to the agent.
With `"allocation": "free"` the route cost picks the exits in every case. See
[`allocation`](#journeys-allocation),
[Journey splits](#journey-splits-waypoint_routing) and
[Models › Routing](/models/routing.md).

**Several journeys per start area.** Give a start area one `journey_weights`
entry for each journey it uses. Two journeys with weights 60 and 40 send 60 %
of the agents along the first sequence and 40 % along the second. A route that
splits at a checkpoint is written as two journeys that share their first
stages.

### Journeys: `allocation`

| Key | Default | Values | Effect |
|---|---|---|---|
| `journeys_v2[].allocation` | `"preference"` | `"preference"`, `"hard"`, `"free"` | `"preference"`: the agent keeps the exit its journey ends at unless a rival exit costs less than `exit_switch_anchor` (0.9) times the allocated route. Rivals are the exits of the spawn area's other journeys or, when its journeys reach one exit only, the exits with an unobstructed direct route from the spawn area. Without rerouting the exit stands. `"hard"`: the agent walks to the journey's exit, with and without rerouting. `"free"`: the journey draws the routes and allocates no exit; the route cost picks the exit among those the spawn area's journeys reach, with and without rerouting. Any other value raises `ValueError` naming the journey. |

One `hard` journey through a spawn area makes the whole area hard. `free` must
be set on all journeys of a spawn area or on none; a mix raises `ValueError`
naming the area. With `free`, the journey weights still split the agents over
the journeys at spawn, but do not decide their exits. The rule
is on [Models › Routing](/models/routing.md#allocated-exit-preference-or-hard).
In the old format the key sits on `journeys[]`.

## Simulation settings

Under `config.simulation_settings`.

| Key | Default | Effect |
|---|---|---|
| `simulationParams.max_simulation_time` | 300 s | The run stops here. The run also ends earlier, with `end_reason` `all_mobile_left`, when only incapacitated agents remain, or with `deadlock` when every mobile agent has stood still for 100 s and no stuck agent's FED dose can still reach its incapacitation threshold before this time; see [Reading the results](outputs.md#reading-the-results). With `--fds-dir` it must not exceed the last FDS slice time by more than one output interval, unless `--allow-fds-horizon-hold` is given ([#340](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/340)). |
| `simulationParams.model_type` | `"CollisionFreeSpeedModel"` | The JuPedSim movement model; see [Movement models › Choosing a model](/models/movement.md#choosing-a-model). |
| `simulationParams.number`, `.radius`, `.v0` | 10, 0.2 m, 1.25 m/s | Deck-wide defaults for a spawn area that does not set its own `number`, `radius` or `v0`, with and without journeys; see [Spawn areas](#spawn-areas-distributionsidparameters). A deck without spawn areas places `number` agents in the whole walkable area. `number` is read with Python's `int()` (3.9 and `"3"` give 3), `radius` and `v0` with `float()`, so numeric strings are accepted; `null` means unset. `number` must be 0 or more, `radius` and `v0` finite and greater than 0, and `true` or `false` is not a number. A value that does not convert, such as `"3.9"` for `number` or `"fast"` for `v0`, a `number` below 0, a `radius` or `v0` of 0, below 0, infinite or NaN (`"1e400"`, `"nan"`), or a boolean, stops the run with a `ValueError` that names the key. |
| `simulationParams.smoke_slice_height` | none (`--smoke-slice-height`, 1.6 m) | Absolute FDS slice height [m] for smoke, gases and sign legibility. It is not relative to the floor, so sloped floors and stages are sampled at the wrong height above the feet ([Limitations](limitations.md#what-is-not-modelled)). `pyfds-evac --smoke-slice-height` overrides it; the run prints the value when it comes from here. `pyfds-evac init` writes the floor level plus `HUMAN_SMOKE_HEIGHT`. The GUI and TUI do not read it yet. |
| `baseSeed` | 42 | Random seed, an integer from 0 to 2**32 - 1; `run.py --seed` overrides it. |

`simulationParams.dt` is the JuPedSim time step in seconds (default 0.01).
It must divide 0.1 s (for example 0.1, 0.05, 0.025, 0.02, 0.01 or 0.005);
0, a negative value, NaN, infinity and a value that is not a number are
rejected with an error that names `simulationParams.dt`. The trajectory
keeps 10 frames/s whatever `dt` is, and `Result.dt` and the run manifest
report the step. Exit times and other schedules take effect at the first
step at or after their time, so up to one `dt` late. The Social Force and
generalized centrifugal force models are untested above 0.01 s and log a
warning there.

### Social force model

Read when `model_type` is `"SocialForceModel"`. The symbols are those of
Helbing, Farkas & Vicsek (2000), Eqs. (1)–(3)
([doi:10.1038/35035023](https://doi.org/10.1038/35035023)); a missing key takes
JuPedSim 1.4.2's default.

| Key (`simulationParams.`) | JuPedSim parameter | Symbol | Unit | Default |
|---|---|---|---|---|
| `sfm_body_force` | `SocialForceModel(body_force=)` | *k* | kg s⁻² | 120000 |
| `sfm_friction` | `SocialForceModel(friction=)` | *κ* | kg m⁻¹ s⁻¹ | always 0, see below |
| `agent_strength` | `agent_scale`, per agent | *A*, agent term | N | 2000 |
| `sfm_obstacle_scale` | `obstacle_scale`, per agent | *A*, wall term | N | 2000 |
| `agent_range` | `force_distance`, per agent | *B* | m | 0.08 |
| `relaxation_time` | `reaction_time`, per agent | *τ* | s | 0.5 |

Negative, non-finite or non-numeric `sfm_body_force`, `sfm_friction` or
`sfm_obstacle_scale` stop the run with `ValueError`. JuPedSim 1.4.2 has
one friction for the agent and wall terms and applies the wall term with
the wrong sign
([jupedsim#1677](https://github.com/PedestrianDynamics/jupedsim/pull/1677)),
so friction is always passed as 0, also when `sfm_friction` is missing
([#635](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/635)).
A deck that declares `sfm_friction` above 0 gets a warning. The run
manifest records what JuPedSim received under `sfm`.

## Spawn areas: `distributions.<id>.parameters`

`parameters` is an object, or the same object as a JSON-encoded string;
both read the same everywhere: the run, `--show-config`, the TUI, the GUI
and the `Scenario` views
([#644](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/644)):

```json
"parameters": {"number": 20, "v0": 1.2}
"parameters": "{\"number\": 20, \"v0\": 1.2}"
```

A missing or `null` `parameters`, a string that is not valid JSON, and a
string or value that is not an object (`"null"`, `"[]"`, `"42"`, `[]`)
read as no parameters, so every key takes its default. The
`Scenario.set_agent_params()`, `set_agent_count()` and
`set_flow_schedule()` setters store an object: a string is replaced by
the object it encodes, with all its keys, and an unreadable value by an
empty object, before the setter's keys are written.

Most scenarios set only `number`, `v0`, `radius`, `use_flow_spawning` and
`use_premovement`; [Examples](#examples) shows each.

A value that "stops the load" in the table below is refused again when
`run_scenario` starts, so a deck changed through `set_agent_params` gets
the same error.

| Key | Default | Range | Effect |
|---|---|---|---|
| `number` | `simulationParams.number`, else 10 | ≥ 0 | Agents placed at the start by number, or added over the window with `use_flow_spawning`. Not read, and not checked, in the percentage modes. No value is taken from another spawn area. |
| `distribution_mode` | `"by_number"` | `by_number`, `by_percentage`, `fill_area`, `until_full` | Any other value stops the load with a `ValueError` naming the distribution and the four modes; `null` reads as unset. `by_percentage` fills the polygon to `percentage` of its capacity estimate: ⌊estimate × `percentage` / 100⌋ agents, at least 1. The estimate is ⌊A / (π r²) / 2⌋ for the spawn area A clipped to the walkable area and the largest agent radius r (`radius`, or mean + 3 × `radius_std` up to 1 m for a Gaussian radius; at least 0.1 m). `number` is not read. The same count applies at the start and with `use_flow_spawning`; `--print-summary` shows it. The `by_percentage` count is exact: when JuPedSim cannot seat it, the run stops with a `SpawnCapacityError`, which near 100 % can happen. `fill_area` and `until_full` take the same count as an upper bound: at the start they place as many agents as fit up to it, the run prints `Distribution '<id>': fill_area placed N of at most M agents`, and the result (`ScenarioResult.fill_placement`, the closing summary line) records it; `--print-summary` shows `up to M agents`, and `--export-only` does not report it as over-full. With or without journeys, every exact count is placed before any fill mode, whatever the deck order, and the fill modes share what is left. |
| `percentage` | 50 (`by_percentage`), 100 (`fill_area`, `until_full`) | whole percent, clamped to 1–100 | Share of the capacity estimate that the percentage modes use (see `distribution_mode`). The value is read as `int(float(value))`; a value that is not a number takes the default, without a message. Not read with `by_number`. |
| `v0` | `simulationParams.v0`, else 1.25 m/s | finite, ≥ 0 | Clear-air walking speed, for every movement model (FDS+Evac `VEL_MEAN`; 1.2 before). Every smoke, irritant and zone factor multiplies this value. |
| `v0_distribution` | `"constant"` | `constant`, `gaussian` | `gaussian` draws per agent with `v0_std`; draws are clipped to [0.1, 5.0] m/s. Any other value, such as `"normal"`, stops the load with a `ValueError` naming the distribution; `null` reads as unset. Only agents placed at the start are drawn; flow-spawned agents take `v0`. |
| `v0_std` | none | finite, ≥ 0, or `null`; draws clipped to [0.1, 5.0] m/s | Spread of the Gaussian draw. A `v0_std` of 0 or `null` gives the constant `v0`. A negative, non-finite, boolean or string value stops the load with a `ValueError` naming the distribution. |
| `radius` | `simulationParams.radius`, else 0.2 m | finite, > 0 | Body radius: packing, spawn spacing, and the `radius + 0.5` m arrival distance at a checkpoint (an agent also arrives when its centre is inside the checkpoint polygon). An agent leaves at an exit when its centre enters the exit polygon or comes within 0.03 m of it. |
| `radius_distribution` | `"constant"` | `constant`, `gaussian` | `gaussian` draws per agent with `radius_std`; any other value stops the load with a `ValueError` naming the distribution, and `null` reads as unset. The draws are clipped to [0.1 m, b], where b = min(max(`radius` + 3 × `radius_std`, 0.1), 1.0) m is the radius placement spaces agents for. Only agents placed at the start are drawn; flow-spawned agents take `radius`. |
| `radius_std` | none | finite, ≥ 0, or `null`; draws clipped to [0.1 m, b] (see `radius_distribution`) | Spread of the Gaussian draw. A `radius_std` of 0 or `null` gives the constant `radius`. A negative, non-finite, boolean or string value fails as for `v0_std`. |
| `use_premovement` | constant 10 s when no pre-movement key is set, with a warning | `true`, `false` | Delay before the agent starts moving. Setting any pre-movement key, including `use_premovement: false`, turns the default off. A `premovement_*` key such as `premovement_param_a` without `use_premovement: true` therefore gives no delay at all, without a message: the key removes the 10 s default and `use_premovement` reads as `false`. Not applied to flow-spawned agents. |
| `premovement_distribution` | `"gamma"` | `gamma`, `lognormal`, `weibull`, `uniform`, `constant` | Distribution of the delay. Another value stops the run with a `ValueError` when the delays are drawn. |
| `premovement_param_a`, `premovement_param_b` | the preset of the distribution | not range-checked | Override the preset. Set both for the override to take effect; `constant` needs only `premovement_param_a`. The two values mean different things per distribution; the meanings, presets and sources are in [Coming from FDS+Evac](coming-from-fds-evac.md#pre-movement-parameters). |
| `premovement_preset` | none | one of the 16 `cvm2_*` names | A constant pre-travel time from C/VM2 Table 3.3 ([list](coming-from-fds-evac.md#cvm2-table-33-presets)). Cannot be combined with `premovement_distribution`, `premovement_param_a/b` or `use_premovement: false`. `premovement_offset_s` adds detection and notification. |
| `premovement_seed` | none | not checked | Separate seed for the pre-movement draw. When set, the pre-movement times are the same for every run seed. |
| `premovement_offset_s` | none | ≥ 0 s | A fixed delay added to every agent's drawn pre-movement time, so nobody starts earlier. It stands for FDS+Evac's detection time, and it is also the way to let the fire develop before the alarm (Pathfinder's time offset for FDS results): the FDS clock is not shifted, agents are in the building from ignition, and while they wait the smoke update skips them, so they accrue no dose (see [Spawn areas](#spawn-areas-distributionsidparameters)). `pyfds-evac init` writes it. It needs `use_premovement: true`, and without it the run stops with a `ValueError`. Applies with and without `journeys`; ignored with flow spawning. |
| `use_flow_spawning` | `false` | truthiness, not type-checked | Add agents over time instead of at the start (no pre-movement then). See [Flow-spawned agents](#flow-spawned-agents). |
| `flow_start_time`, `flow_end_time` | 0 s, 10 s | not checked; the run uses start = max(0, `flow_start_time`) and end = max(start + 0.1, `flow_end_time`) | Window of flow spawning. A flow agent keeps twice the larger radius from every agent already in the run; while no position in the area is that free, it waits, and one still waiting when the window closes does not enter (`agents_not_spawned`); a run whose building then empties ends there (`end_reason` `flows_closed`). Besides that spacing, only a position JuPedSim refuses (too close to an agent or a wall, or outside the walkable area) makes the agent wait; any other error while building a flow agent, such as no valid entry stage, no exit or exit journey, or an invalid agent parameter, stops the run with an error naming the distribution, its source and the position, and is not counted in `agents_not_spawned`. |
| `flow_schedule` | none | a list of windows | Flow windows that replace `flow_start_time`, `flow_end_time` and `number`: each `{"flow_start_time", "flow_end_time", "number"}` (aliases `start_time_s`, `end_time_s`, `sim_count`) adds `number` agents at evenly spaced times within its window, as written, at most one per time step (`simulationParams.dt`, 0.01 s by default); a window shorter than `number` × `dt`, or one whose agents per second exceed the area's capacity estimate, stops the run. Agents of a window that the time limit cuts off count as not spawned; a run whose building empties after the last flow window with agents still to enter closed ends then (`end_reason` `flows_closed`). An entry that is not an object, a time that is not a finite number, a start below 0, an end not after the start or a `number` that is not a whole number ≥ 1 stops the run. Each of these errors is a `SpawnConfigError` (a `ValueError`) that names the distribution, printed by the CLI in one line; `--export-only` reports the same. `Scenario.set_flow_schedule()` writes it. |
| `initial_number` | 0 | ≥ 0 | With `flow_schedule`: agents placed at the start beside the scheduled ones, checked against the area's capacity as `number` is. Ignored, and not checked, without `flow_schedule`. |
| `familiarity` | `"full"` | `full`, `discovery`, a probability in [0, 1], or an object `{exit_id: p}` | What the agents know of the exits at the start; see [Models › Wayfinding](/models/wayfinding.md). The object form makes each listed exit known with probability p, drawn once per agent in the order of `exits`; an unlisted exit is unknown, and an empty object is `discovery`. The agents then learn as under `discovery`, also when every p is 1. An id that is not in `exits`, or a p outside [0, 1] or not a number, stops the run. Any other string, including `"0.5"` and `"Full"`, stops the run with a `ValueError`. `true` is accepted as 1.0, although the object form rejects booleans. |
| `entrance` | none | an exit id, or a list of exit ids | The exits, reachable from the spawn area, that the agents know from the start; an id that is not in `exits` stops the run, and an exit no route from the spawn area reaches is reported as a warning. `pyfds-evac init` writes a list for a group whose `KNOWN_DOOR_NAMES` has several doors with probability 1. |
| `no_known_exit` | `"default_route"` | `default_route`, `explore`, `return`, `stay` | What an agent does while no exit is reachable in its map. `default_route` (the FDS+Evac counterpart) follows the journey, or without one the nearest exit on foot, and flags leaving by an exit not in the map. `explore`, `return` and `stay` need rerouting and are refused with `--smoke-blind`; see [Models › Wayfinding §2.4](/models/wayfinding.md#2-the-knowledge-contract). |
| `population` | none | any value | A free label. When at least one distribution has the key, the run writes the table `agent_distributions` into the trajectory SQLite ([Outputs](outputs.md#trajectory-sqlite)). The value is not read, so any value switches the table on. The `station_fahy` and `station_nist` decks use it. |
| `coordinates` (beside `parameters`, not inside) | required | a polygon, as a list of corners | The spawn area. The set-up without journeys leaves out an area with fewer than three corners. `journey_weights` also sits beside `parameters`; see [Journeys](#journeys-journeys_v2). |

A spawn area's own `number`, `radius` and `v0` are read as the
`simulationParams` values are: `number` with `int()`, `radius` and `v0`
with `float()`, so numeric strings are accepted, and `true` or `false` is
not a number. The bounds are the same with one exception: a spawn area's
`v0` may be 0, which places agents that stand still (the stationary FED
verification cases use it), while `simulationParams.v0` must be greater
than 0, since it is the speed of every spawn area that sets none. A value
that does not convert or is out of range, such as `"-1"` for `number` or
`"nan"` for `v0`, stops the run at the start with a `ValueError` that
names the distribution and the key (`desired_speed` when the deck set that
alias). `null` means unset, as for the `simulationParams` values: the
spawn area takes the deck-wide default
([#649](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/649)).

`desired_speed`, `desired_speed_distribution` and `desired_speed_std` are
aliases of `v0`, `v0_distribution` and `v0_std`. An alias set alone is used
as its `v0*` key. An alias and its `v0*` key with the same value are
accepted; with different values the run stops at the start with a
`ValueError` that names the distribution and both keys
([Troubleshooting](troubleshooting.md#errors)). `--show-config`, the TUI
and the GUI report the same error before a run. This check applies to the
scenario JSON; `Scenario.set_agent_params()` in Python lets `desired_speed`
win instead
([#586](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/586)).

While an agent waits out its pre-movement time, the smoke update skips it, so
it starts at its full clear-air speed.

### Flow-spawned agents

Agents added with `use_flow_spawning` or `flow_schedule` read these keys:
`number` (the total over the window), `distribution_mode` and `percentage`
(the count), `radius`, `v0`, `familiarity`, `entrance` and `no_known_exit`.
They do not read `v0_distribution`, `v0_std`, `radius_distribution` or
`radius_std`: a flow agent takes `v0` and `radius` as written. They have no
pre-movement, so every `premovement_*` key is ignored for them. The
three knowledge keys reach a flow agent only when it has a routed path.
Agents from `initial_number` are placed at the start and read every key.

### Examples

Minimal: only the agent count. The agents get `v0` 1.25 m/s and `radius`
0.2 m, and the run warns that it applied the default 10 s pre-movement.

```json
"parameters": {"number": 20}
```

Flow spawning, 30 agents over the first 60 s:

```json
"parameters": {"number": 30, "use_flow_spawning": true,
               "flow_start_time": 0, "flow_end_time": 60}
```

The same with a schedule, 5 agents at the start and 10 agents in each of
two windows:

```json
"parameters": {"initial_number": 5,
               "flow_schedule": [
                 {"flow_start_time": 0,  "flow_end_time": 30, "number": 10},
                 {"flow_start_time": 60, "flow_end_time": 90, "number": 10}]}
```

A lognormal pre-movement time with a 60 s detection offset. The two
parameters are the lognormal preset (Lovreglio et al., 2019, Table 3,
Business Cluster 1; see
[Coming from FDS+Evac](coming-from-fds-evac.md#pre-movement-parameters));
its median pre-movement time is about 98 s (e^4.586) before the 60 s
offset. `premovement_offset_s` needs `use_premovement: true`:

```json
"parameters": {"number": 20, "use_premovement": true,
               "premovement_distribution": "lognormal",
               "premovement_param_a": 4.586, "premovement_param_b": 0.967,
               "premovement_offset_s": 60}
```

Agents that know no exit at the start and explore; `explore` needs
rerouting and is refused with `--smoke-blind`:

```json
"parameters": {"number": 10, "familiarity": "discovery",
               "no_known_exit": "explore"}
```

## Keys the run does not read

A key that the run does not read is dropped: `{"numbr": 5}` in
`parameters` leaves `number` at 10. The loader logs one warning per key,
naming it and where it is, and goes on; it is not an error. It checks
four places: the keys of `distributions.*.parameters`, of `routing`, of
`simulationParams`, and the top level of the file. Keys that the
JuPedSim web app writes and this package does not read
(`project_version`, `obstacles`, `queues`, `waiting_sets` and
`background_image` at the top level; `T`, `s0` and `time_gap` in
`simulationParams`) do not warn.

Nothing else is checked, so a misspelled key there gives no message:

- the entries of `exits`, `checkpoints`, `waypoints` and `zones`,
  including the `sign` of an exit, checkpoint or waypoint;
- the journeys (`journeys`, `journeys_v2`, `transitions`,
  `waypoint_routing`);
- the keys of `config` other than `simulation_settings`, and of
  `config.simulation_settings` other than `simulationParams`: a
  misspelled `baseSeed` there runs with the default seed 42, without a
  warning.

The keys in `REMOVED_ROUTING_KEYS` are still refused. A misspelled key
therefore changes nothing, with one exception: any key starting with
`premovement_` counts as a pre-movement setting and turns the 10 s
default off, so `premovement_typo` removes the delay, with the warning
as the only message.

- `fahy_row`, `fahy_class` and `population` are allowed without a
  warning. The run does not read `fahy_row` and `fahy_class`; only the
  scripts in `assets/station_fahy/` and `assets/station_nist/` do.
  `population` switches on the `agent_distributions` table (see
  `population` above).
- `queues`, `waiting_sets`, `obstacles`, `background_image` and
  `project_version` at the top level are not read by the run.
- `type` in a distribution has no reader in `pyfds_evac/core`.

## Exits: `exits.<id>`

| Key | Default | Effect |
|---|---|---|
| `coordinates` | required | Exit polygon. |
| `enable_throughput_throttling`, `max_throughput` | `false`, 0 | Cap the removal rate at the exit: an agent whose centre is inside the exit polygon, or within 0.03 m of it, is removed only if at least 1/`max_throughput` s have passed since the last removal there; otherwise it waits. A throttled exit is steered directly. This caps the rate; it does not model door flow. A `max_throughput` of 0 disables the cap. |
| `capacity_agents_per_s` | `routing.default_exit_capacity` (1.3 agents/s) | Exit capacity used to estimate queue time when routes are priced. |
| `open_from_s` | none (open from the start) | The exit opens at this time [s], a finite number ≥ 0. |
| `closed_after_s` | none (never closes) | The exit closes at this time [s], a finite number ≥ 0 and greater than `open_from_s`. |
| `sign` | an omni-directional sign at the exit's centre, `c` = 3 | The sign agents read; keys below. `false`: no sign. |

An exit with `open_from_s` or `closed_after_s` is open while
`open_from_s` ≤ *t* < `closed_after_s`
([#373](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/373)). While
it is closed:

- it removes nobody: an agent standing in it waits there;
- routes are ranked without it, both the opening choice and every
  re-evaluation, and it is no target for exploring or wandering. An exit is
  judged by whether it is open at the time of ranking, not at the time the
  agent would arrive;
- an agent whose route ends at it re-evaluates at the next reroute check
  (every second), whatever `--reroute-interval` says, and takes the best open
  exit it knows. The switch is logged with the reason `exit_closed` when the
  exit has closed (`closed_after_s` passed). An exit that has not opened yet
  (`open_from_s` still ahead) was never the agent's exit: the first open exit
  it is given is logged as `initial`. An agent
  that knows no open exit acts by its spawn area's `no_known_exit` mode. Under
  the default, `default_route`, it walks to the nearest open exit on foot,
  which need not be in its map, and the switch is logged as `default_route`.
  Under `explore` it is not told of another exit: it heads for a known node it
  has not visited, or else wanders over the nodes it knows; an agent that
  knows only its spawn area and the closed exit has neither, so it walks on
  to the closed exit. Once there it turns back to the node it came from and
  looks from its node point, then stands there if it learns nothing (#946).
  With every exit closed, an agent under `default_route` keeps its route and
  waits; under `explore` or `return` it turns back at its exit as above.

When an exit opens, nobody is made to re-decide: an agent takes it at its next
regular re-evaluation, up to `--reroute-interval` later.

A run without rerouting (`--no-enable-rerouting` or `--smoke-blind`) honours
the schedule too
([#395](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/395)). At the
same one-second check, only the agents whose route ends at a closed exit
choose again, once for each closure, scored as their opening choice is: on
the map they hold, without the queue term, with the smoke at that time, or in
clear air when the run is smoke-blind. An agent that knows no open exit takes
the default route to the nearest open exit on foot; with no exit open it waits
and is checked again every second. The route history logs the switches:
`exit_closed` for an exit that has closed, `initial` for an agent whose exit
has not opened yet and is sent to an open one it knows, and `default_route`
for an agent sent to an exit it does not know. Without rerouting nobody
re-decides when an exit opens.

A schedule cannot be combined with `--replay-exits`, and a run with a
scheduled exit stops with an error when an agent walks a JuPedSim journey
instead of a routed path (a spawn area with no journey in a scenario that has
journeys). Without a schedule nothing changes.

### Signs: `sign`

Exits, checkpoints and waypoints can carry a `sign`. A node without one gets
an omni-directional sign at its position with `c` = 3, so every exit is
subject to smoke-dependent legibility.

`"sign": false` gives the node no sign, for an exit nobody can see from the
room, the case the Station validation needs (Fahy); `assets/station_fahy`
does not set it yet. A discovery agent
then never learns that exit or checkpoint by sight or by reaching a
neighbouring node, with or without a visibility model; it knows it only
through `"full"` familiarity, the familiarity draw or the distribution's
`entrance` (#376). An agent that arrives on the node while walking a route it
knew learns it as before. `null` or no `sign` keeps the default sign, and
`false` is the only boolean value that is read (`true` is not valid). An agent
that knows no exit under the default `no_known_exit` mode `"default_route"`
still walks its default route, which may end at an unsigned exit; `"explore"`
avoids that. If every way out of a spawn area runs through unsigned nodes, its
`explore`, `return` and `stay` agents that have no `entrance` and no
familiarity can learn no exit and stay where they
spawned; the run warns once per such distribution.

| Key | Default | Effect |
|---|---|---|
| `x`, `y` | required in an authored `sign` | Sign position [m]. |
| `alpha` | none (omni-directional) | Bearing the sign faces [°], clockwise from north (+y); the sign is readable only from the side it faces. |
| `c` | 3 | The constant *C* of the legibility law *V* = *C*/*K*. |
| `max_distance` | `--max-sign-distance` (30 m) | Farthest reading distance for this sign, even in clear air. |

The legibility rule is on [Models › Wayfinding](/models/wayfinding.md).

## Checkpoints and zones

| Key | Object | Default | Effect |
|---|---|---|---|
| `coordinates` | both | required | Polygon. |
| `speed_factor` | both | 1.0 | Multiplies the speed of agents inside; clipped to [0, 3]. A negative or non-numeric value becomes 1.0. |
| `waiting_time` | checkpoint | 0 s | Time agents wait at the checkpoint. |
| `waiting_time_distribution`, `waiting_time_std` | checkpoint | constant, 1.0 s | `"gaussian"` draws the wait per agent. |
| `enable_throughput_throttling`, `max_throughput` | checkpoint | `false`, 1.0 | Cap the flow through the checkpoint. |

Where to draw checkpoints, how large, and how they join the route graph:
[How do I place checkpoints?](howto-place-checkpoints.md).

## Old format (still read)

Files written before `journeys_v2` carry `journeys` (the stages of each
journey), `transitions` (the `from → to` pairs) and, for a split, a top-level
`waypoint_routing`. They load and run as before. The loader reads
`journeys_v2` only when `journeys` is empty: a file that has both runs on
`journeys`. A journey in `journeys` needs its `transitions`
([#504](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/504)).

`pyfds-evac-convert` rewrites such a file as `journeys_v2`:

```bash
pyfds-evac-convert config.json -o config_v2.json
```

Each route a start area walks becomes one `journeys_v2` entry, listed in that
start area's `journey_weights` with weights scaled to sum to 100 where that keeps the split unchanged. Exit shares at a
checkpoint become one weighted entry per branch, and a patrol that returns to
its first checkpoint becomes `"loop": true`. A start area whose journey
leaves the exit to the route choice gets no journey, and the command prints a
note for it. The command stops with `error: …` and exit code 1 when a loop
returns to a stage other than the first, when `waypoint_routing` cannot be
written as separate branches, or when the file has both `journeys` and
`journeys_v2`.

### Journey splits: `waypoint_routing`

A journey in which a checkpoint has more than one outgoing transition needs
the shares of agents that take each branch:

```text
"waypoint_routing": {
  "<checkpoint id>": {
    "<journey id>": {
      "destinations": [ { "target": "<stage id>", "percentage": 60 }, … ]
    }
  }
}
```

| Key | Default | Effect |
|---|---|---|
| `destinations[].target` | required | A stage the journey's transitions lead to from this checkpoint. Every such stage must be listed. |
| `destinations[].percentage` | 0 | Share of the agents sent to `target`. The sum must be greater than 0. |

Without it, or with a target missing, the set-up stops with `Explicit
routing required for <checkpoint> in <journey>` or `Explicit routing for
<checkpoint> in <journey> is incomplete` (`_create_journeys_with_percentages`
in `simulation_init.py`). The shares set the authored journey only. With
rerouting on, the default of `run.py`, an agent leaves its share's exit for a
clearly cheaper one: in `assets/t_junction` with 40 agents, shares of 99/1 and 1/99
both sent all 40 to the nearer east exit, while with `--no-enable-rerouting`
99/1 sent all 40 west. JuPedSim Web does not write this key. In `journeys_v2` a split is two journeys with weights.

## Route choice: `routing`

The `routing` block sets the route-cost model. Its keys, defaults and the
constants that no key can set are listed in one place,
[Models › Routing › Parameters](/models/routing.md#parameters).
`cost_model` must be exactly `"gate"` or `"additive"` (lower case); without
the key it is `"gate"`. Any other value stops the run with a `ValueError`
that lists the two names, also with `--no-enable-rerouting`, since the first
exit choice uses the cost model too.

`fallback_return_lockout_s`, the 10 s return lockout between two refused
routes ([#458](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/458)), was removed in [#187](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/187). A scenario that still sets
it stops with a `ValueError` naming the removal, also with
`--no-enable-rerouting`; delete the key. `path_switch_anchor`, the
fraction of the walked path's `rank_cost` a new path to the same exit
had to come in under, was removed in the same issue and is refused the
same way: the path is now taken whenever it is strictly cheaper.
`tau_return_margin`, the
factor (0.8) on `tau_max` that a rival exit's optical depth had to come in
under, was removed in the same issue and is refused the same way: every
exit is now refused above `tau_max`. `fed_return_margin`, the
fraction of `fed_rejection_threshold` above which a rival exit was
refused for dose, was removed in the same issue and is refused the same
way: a rival is now held to `fed_rejection_threshold`, as the current
exit is. `impassable_extinction_threshold`, the route-average extinction
above which the additive model fled a non-visible route regardless of the
exit-switch anchor, was removed in [#835](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/835)
(part of #187) and is refused the same way: smoke never bypasses the anchor,
only a FED violation does.

Each switching margin must be a number in its range, or the run stops with
a `ValueError` naming the key, also with `--no-enable-rerouting`:
`exit_switch_anchor`,
`current_exit_discount` and `clean_exit_margin` in
(0, 1]; `tau_deadband` and `fallback_switch_margin` in [0, 1]. The
value that switches a margin off is in range: 1, or 0 for `tau_deadband`
and `fallback_switch_margin`. `fallback_switch_margin` = 1 keeps the
current exit between two refused routes unless it must be fled, the
scenario-file way to the hold rule.

The `routing` keys `alpha`, `beta`, `min_speed_factor` and
`base_speed_m_per_s` only estimate travel time when a route is priced. They
do not change how fast agents walk.

`fed_rate_memo` (default `true`) remembers the FED rate a route reads at a
point for the run; `false` reads the model every time. It changes run time
only; see [Segment caching](routing.md#segment-caching). A value that is
not `true` or `false` stops the run with a `ValueError` naming the key.

## Not in the JSON

Some parameters exist only in Python, as fields of a config object:

- the smoke-speed law and its parameters (`SmokeSpeedConfig`: `speed_law`,
  `alpha`, `beta`, `min_speed_factor`, `visibility_factor_c`); a configured run
  always uses the Lund law with the defaults on
  [Models › Smoke speed](/models/smoke-speed.md#parameters);
- `RerouteConfig.exit_switch_anchor`, which, when set,
  overrides the `routing` key `exit_switch_anchor` for that run.
