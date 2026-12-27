# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Upgrading

- Weighted journeys to different exits now take effect (#1050), so exit
  shares of such decks change. Without rerouting (`--no-enable-rerouting`,
  `--smoke-blind`, `run_scenario()` without a `reroute_config`) every journey
  agent now keeps its journey's exit unless it is closed or unknown to the
  agent; before, a cheaper exit replaced it at spawn. A deck whose weights
  are placeholders sets `"allocation": "free"` on its journeys (#1052).

### Added

- `"allocation": "free"` on a journey: it draws the routes and allocates no
  exit, so the route cost picks the exit among those the spawn area's journeys
  reach, with and without rerouting (#1052). It must be set on all journeys of
  a spawn area or on none. The Schröder 2015 route decks and the T-junction
  `config_initial_pre*` decks set it and keep their published results.

- The Schröder 2015 study page compares the route result on the C/VM2
  sensitivity fire with the PVC main fire: `gate` moves agents to exit E on
  both, by 0.147 and 0.177 of the crowd (#1013).

### Fixed

- A journey that cannot be walked as written now stops the load with an
  error: a `sequence` that names a stage twice, an unknown stage or an exit
  before its end, and a `journey_weights` entry for a journey that is not
  defined. Before, agents skipped stages or walked to the nearest exit
  without a message.

- The exit a journey allocates belongs to the agent, not to the spawn area
  (#1050). When the journeys of one spawn area ended at different exits, the
  allocation was dropped at spawn and the exits were those of a deck without
  journeys. Now `"allocation": "hard"` keeps each agent on its journey's exit
  for the whole run, the default `"preference"` yields only to an exit below
  `exit_switch_anchor` times the allocated route and writes an
  `allocation_preference` row, and without rerouting the drawn exits stand.

## [0.9.0] - 2026-11-21

### Upgrading

- AnticipationVelocityModel runs use a wall buffer of 0.0 m, where JuPedSim's
  default is 0.1 m, so agents reach an exit that is flush with a wall and
  0.2 m deep (#975: 6 of 6 out, 0 of 6 before). AVM results change; other
  models do not. AVM stays not recommended.
- The opt-in irritant slowdown (`--enable-fic-speed`) no longer takes
  `--fic-alpha` or `--fic-min-factor`, and `TenabilityConfig` no longer
  has `fic_alpha` or `fic_min_factor`. Drop them from command lines and
  scripts: the CLI rejects them and the config raises `TypeError`.
- An `entrance` id that is not in `exits` now stops the run, naming the
  distribution; it was ignored before (#136).
- pyFDS-Evac requires `pedpy>=1.5.1` (was unpinned, 1.4.0 locked), the first
  release with `compute_rset_map`.

### Added

- `assets/schroeder2015_route/a047_cvm2_h40/` is a sensitivity fire for
  the Schröder 2015 route study: the main fire with the NZ C/VM2
  pre-flashover growth and species (0.0469 kW/s², soot 0.07, CO 0.04
  kg/kg), capped at 1.5 MW like the study fires. Its FDS run is in
  `fds-evac-data/schroeder2015-route/a047_cvm2_h40/`; Room 3 stays below
  280 °C, so no post-flashover yields are needed. Evacuation runs on it
  are #1013 (#419).
- `assets/station_fahy/score_owed.py` scores the Station study's owed
  pre-registration items beside the frozen `validate.py`: the V4 NIST
  construct, V5, V6 (HRR, T5, T6), survival of W differences under Fahy
  resampling, heat and raised-floor FED, the vestibule count and the
  censored shares and t_jam splits. `docs/study-station.md` reports the
  results (#950).
- `--heat-radiant-source radiometer` with `--heat-radiometer-orientation x,y,z`
  takes the radiant term of the total-flux heat dose from FDS
  `RADIOMETER GAS` devices of one orientation, with no orientation factor
  (#276). The orientation is required with the source and an error without
  it. The reading is bilinear in x and y and linear in time over a regular
  grid at the `TEMPERATURE` slice height (within half a cell); the 2.5 kW/m²
  threshold acts on the net reading and convection h (T_g - T_s) / 1000 is
  added after it from the slice, once. The deck is parsed and the run stops
  if `GAUGE_TEMPERATURE` differs from `--heat-skin-temperature` or the deck
  is missing; an agent inside the slice but outside the grid, or a case
  without matching radiometers (the message shows the `&DEVC` line to add),
  stops the run. With `--heat-regime layer` the layer term is dropped (one
  warning); `--heat-emissivity` and `--heat-u-factor` are ignored. The FED
  history gains `heat_radiometer_kw_m2` and `heat_radiometer_incident_kw_m2`,
  and `heat_flux_parameters` records the source, orientation, gauge
  temperature and emissivity, device count, grid origin and spacing, and the
  sha256 of the deck. Default runs are unchanged. Against the #224 FDS
  gauges the radiometer term and q - gauge = h (T_slice - T_dev) / 1000 hold
  to 1e-6 kW/m²; all 63 #308 comparisons are inside ±30 % (the layer term had
  54 of 63).
- `pyfds_evac.analysis` gains `plot_maps` (ASET, RSET, DIFF and the deciding
  criterion as one matplotlib figure; #1002), `AsetMap.deciding()` (which
  criterion sets each cell's ASET, ties joined with `+`; #1003) and
  `load_exit_times` (#1001). The CLI writes an `agent_exits(id, exit_time_s)`
  table into every `--output-sqlite` file, so `rset_map` can censor by agent
  for a CLI run too; the base JuPedSim tables are unchanged.
  `examples/aset_rset_maps.py` draws its figure with `plot_maps`.
- A run reports an execution (`finished`, `cancelled`, `crashed`) and an
  outcome (`completed`, `incomplete`, `rejected`, `no_result`) apart (#535).
  `ResultEvent` gains `execution` and `outcome`; the manifest `outcome` block
  gains `execution: "finished"`. `end_reason` stays the sub-reason, and
  `deadlock.ended_run` still tells a deadlock that ended the run from one that
  was only seen. `ResultEvent.status` and `exit_code` stay as legacy values
  derived from the pair; exit codes are unchanged (0, 2, 1). The stop reason is
  worded in one place (`frontend.stop_reason_phrase`), so the exported script
  now words a deadlock as the CLI does ("deadlock, N agents stuck since t = s,").
  The Web GUI and the terminal UI read the pair and word a refused run
  ("Configuration rejected, no simulation was run") apart from a crash ("Run
  crashed, no result"); both come from `frontend.execution_outcome`.
- `--heat-endpoint` checks the SFPE Ch. 63 humidity limit (p. 2383, < 10 %
  water vapour by volume) when the FDS case has a `WATER VAPOR VOLUME
  FRACTION` slice: `heat_humidity` reads `ok` or `humid` per FED row, with the
  sampled `heat_water_vapour_fraction`, and `heat_validity` in the manifest
  gains `humid_rows`, `humid_agents` and `max_water_vapour_fraction`. One
  warning is logged when any sample is humid. Observational only: dose and
  thresholds are unchanged; without the slice the output is as before (#272).
- `--output-fed-summary` writes one row per agent with the first time the
  gas FED, heat FED, FIC and visibility reached their thresholds, the margin
  to the exit time, and a `pass`/`fail`/`open` outcome; an agent still inside
  is censored, not computed from the last frame; heat is `not_evaluated`
  without a TEMPERATURE slice (#210). Thresholds: `--summary-fed-low`,
  `--summary-fed-high`, `--summary-visibility-limit-m` (10 m),
  `--summary-visibility-c` (3). `ScenarioResult.exit_times` and
  `ScenarioResult.exposure_summary()` are new, and a new how-to,
  [ASET/RSET check with FED](docs/howto-aset-rset-check.md).
- `pyfds_evac.analysis` builds ASET, RSET and DIFF maps from a finished run
  and its FDS output, after Schröder et al. (2020) (#210). ASET: the first
  time K reaches C / V_lim (10 m and C = 3, so 0.3 1/m by default), the gas
  temperature reaches 45 degC (50 degC by stay class), or the toxic or heat
  FED of a person standing still from t = 0 reaches 0.3, read at the slice
  nodes with the engine's sampling and its own FED rate functions. RSET:
  PedPy `compute_rset_map`, with cells that hold an agent who never left
  marked censored. DIFF has five states (pass, fail, ASET open, RSET
  censored, undetermined), measures on the intersection and the union of the
  two supports, C without binning, and seed pooling (95th percentile map,
  bootstrap intervals). New page [ASET, RSET and DIFF
  maps](docs/aset-rset-maps.md) and `examples/aset_rset_maps.py`; the docs
  gain an Analysis section that holds the RSET-ensemble how-to (old URL kept
  as an alias). No simulation output changes.
- `--output-fed-history` has `hcl_ppm` after `no2_ppm`, and `hbr_ppm`,
  `hf_ppm`, `so2_ppm`, `acrolein_ppm`, `formaldehyde_ppm` after it when the
  run samples that species (#210). The file gains columns; no value changes.
- Verification of Pathfinder's two FED cases (#208), on the new page
  [Pathfinder's FED cases](docs/testing-pathfinder-fed.md): a moving occupant
  through three gas mixtures reproduces Pathfinder's hand value 0.07896 to
  1e-4 with the FED rate functions (three equal 10 m regions and ideal-gas
  mass-to-volume conversion are assumptions; the O2 term is active in all
  three), and to 9.9e-4 through the run loop; a stationary occupant in a new
  FDS fire deck (`assets/pathfinder_fed_stationary`) matches FDS's own `FED`
  device within 0.1 % at 119 s. Tests only; no model change.
- A measurement of node-centred against cell-centred slice readings at 1.6 m
  (#231): `assets/slice_node_vs_cell`, `scripts/verification/slice_node_vs_cell.py`
  and the page "Node-centred against cell-centred slices" report how far the
  value pyFDS-Evac reads from a default slice is from the cell value FDS+Evac
  uses, for K, the speed factor and the gas and heat FED rates. No change to
  the sampling code; `CELL_CENTERED=T` slices were already read.
- Every model warns, at setup and in the effective configuration, when the
  region an agent centre can occupy (the walkable area eroded by the largest
  spawn radius plus the model's wall clearance) is farther than 0.03 m from an
  exit, since agents heading straight at it can stop short (#975). The
  clearance is 0 m for AnticipationVelocityModel, 0.02 m for
  CollisionFreeSpeedModel and CollisionFreeSpeedModelV2, and 0 otherwise. A
  single-agent bound, not a guarantee.

- `--fed-activity-level rest|light|heavy` (`DefaultFedConfig.activity_level`,
  default `light`) scales the CO term of the gas FED by 0.255, 1 or 3.0
  (Purser, SFPE Ch. 63); light work is unchanged and equals FDS 6.7.6,
  which ignores `FED_ACTIVITY`. The run manifest records `activity_level`
  under `gas_fed` (#135).

- `familiarity` accepts an object `{exit_id: p}`: each listed exit is known
  at the start with probability p, drawn once per agent, and an unlisted
  exit is unknown, as in FDS+Evac's `KNOWN_DOOR_PROBS`. A uniform object
  gives the scalar result seed for seed; the key absent, a name or a number
  behave as before. `pyfds-evac init` writes `KNOWN_DOOR_PROBS` below 1 into
  the object, which changes the output for the `MonStairs` and
  `HUT_Library` guide decks. An id in the object that is not in
  `exits` stops the run, and an `entrance` or `familiarity` exit no route
  from the spawn area reaches draws a warning (#136).
- `--output-knowledge-history CSV` writes one row per exit an agent came
  to know: `time_s`, `agent_id`, `exit_id` and `how` (`entrance`,
  `familiarity_draw`, `sight`, `arrival`, `look`), the exits known at
  spawn included; from Python, `ScenarioResult.knowledge_history`
  (#943). Command line only.
- `entrance` accepts a list of exit ids. `pyfds-evac init` maps the doors
  of `KNOWN_DOOR_NAMES` with probability 1 to that list, so agents of an
  FDS+Evac group that knows two of four exits start knowing exactly
  those two; doors with a probability below 1 go to the per-exit
  `familiarity` object (#940, #136).
- `assets/station_fahy/build_scenario.py --full` and
  `assets/station_nist/build_scenario.py --full` also write
  `config_full.json`: the 333 placed survivors labelled `placed`, plus 22
  `unplaced` survivors and 100 `victim` agents spread over the 12 areas in
  proportion to the placed survivors. `config.json` is unchanged on the
  hand deck (#375).
- Verification: case e of `assets/iso_table22_coupled` (ISO 20414 Test 19)
  runs 200 ppm HCN and 50 ppm NO2 with 2 % CO2 and 21 % O2 through FDS
  and the occupant, covering the HCN - NOx correction, the NOx and NO2
  irritant terms and HV_CO2 on every term. The crossing (hand 193.18 s,
  FDS `FED` device 193.18 s, simulated stop 194.0 s) is tested in
  `tests/test_iso_table22_coupled_e.py`; NO and the other six irritants
  stay untested (#257).
- A distribution may carry `parameters.population` in `placed`,
  `unplaced` or `victim` (absent means `placed`). For a scenario with such
  a label, `--output-sqlite` adds an `agent_distributions(id,
  distribution)` table to the trajectory file, and
  `assets/station_fahy/validate.py` leaves `unplaced` and `victim` agents
  out of T1, W, the same-agent set and the censored count, prints how many
  it excluded, and reports the shares of placed survivors incapacitated
  (recorded FED >= 1) and censored at the horizon. Runs without a label
  are scored and written as before (#383).
- `--output-pre-evacuation-times CSV` writes one row per agent with a
  pre-movement time: `agent_id`, `distribution`, `premovement_time_s`
  and `movement_start_s` (empty if never released); from Python,
  `ScenarioResult.pre_evacuation_times` (#120). Command line only.
- Verification: the `constant` pre-movement preset is checked to give
  every agent exactly 10 s (FDS+Evac `PRE_MEAN`) and to follow
  `premovement_param_a` (A6.5 in `test_premovement_verif.py`, #309).
- Verification: A2.9–A2.13 check the gas FED term by term against
  the FDS forms it implements: HCN minus NO and NO2 with its clamp at
  zero, the CO2 factor at and above zero, the O2 gate following
  `o2_threshold_percent`, CO2 multiplying every term except O2, and
  seconds converted to minutes once (#149).

### Changed

- The heat page states the limit of the hot-layer term: with a descending
  layer every layer-base choice reads the radiant flux 40–50 % low against
  FDS radiometers, and the radiometer source is the pointer (#274; no code
  change).
- `assets/Haspel/README.md` presents Haspel as a demonstration case with no
  reference result; the PathFinder comparison is dropped, because that
  student project is unpublished and cannot be cited (#230).
- The Schröder study scripts and `scripts/docs/first_fds_case_aset.py` are
  thin wrappers over `pyfds_evac.analysis` (#997); their own FED formulas and
  left-sum doses are gone. Figures are unchanged. Dose crossings now use the
  engine's right-endpoint rule, so the standing-person FED 0.3 times on
  [Your first FDS case](docs/first-fds-case.md) are 1 s earlier (260, 254,
  261 s) and the total-flux heat dose on the Schröder page reaches 0.3 at
  258 s (0.1 m) and 392 s (two doors), 1 s earlier. The study maps count each
  cell's real floor area. `read_level_crossing` reads a first crossing of any
  slice quantity, and the opt-in release check also covers the `exists` rule.
- With a gas or heat FED model on, a deadlock no longer ends the run while
  a stuck agent's dose can still reach its incapacitation threshold before
  `max_simulation_time` at its latest FED rate (gas or heat, the agent's own
  threshold). The run logs the detection once and goes on, so the stuck
  agents' incapacitation is recorded, and the criterion is rechecked at
  every deadlock check. `metrics["deadlock"]` gains `ended_run`; runs
  without a FED model, in cool air, or with a zero rate end as before
  (#988). The `fed_incap_heat_150c` seeds 43, 44 and 47 now stop
  100, 98 and 100 agents, as before #893.

- The queue term of `w_queue > 0` counts the agents ahead of the deciding
  agent, not a global tally (#89). `N_ahead` is the agents counted at the
  exit that are strictly closer to the exit centroid (straight line) than the
  agent, itself excluded, from the positions of the reroute pass; an agent
  that switches earlier in the pass is counted at its new exit. The head of a
  queue was charged for the whole queue, so who diverted depended on the
  evaluation order: on the T-junction deck (100 agents, `w_queue = 1`,
  seeds 1-3) re-pricing the logged congestion switches with `N_ahead` removes
  36 of 134 (27 %), a one-step re-score, and some switchers had nobody ahead
  at all. Runs
  with `w_queue > 0` change; at the default `w_queue = 0` the route, cost and exit
  histories are identical, and the route cost history CSV gains the
  `exit_queue_ahead` column. The weight is not refitted: `N_ahead` still grows
  with the crowd, so `w_queue` keeps no crowd-size-independent value. The
  route cost history gains `exit_queue_ahead` (`N_ahead`, 0 while `w_queue`
  is 0); `exit_count` keeps its meaning, every agent counted at the exit, and
  `queue_time_s` is now `exit_queue_ahead / exit_capacity`.

- `simulationParams.dt` is honoured (#922). It was ignored before: every run
  stepped at 0.01 s. It now sets the JuPedSim step and `Result.dt`; it
  must divide 0.1 s, and the trajectory stays at 10 frames/s. The asset
  decks that said 0.05 were set to 0.01, the step they always ran at, so
  their results do not change. Decks without `dt` run as before. The run
  manifest records `dt`, and the effective inputs show `dt_s` and
  `dt_origin`. `pyfds-evac` refuses a bad `dt` in one line, also with
  `--export-only`, and a Social Force or GCFM run above 0.01 s logs a
  warning. The re-evaluation stagger of the agents no longer depends on
  `dt`: it is computed on the 0.01 s grid and rounded up to a step, kept below the interval.
- Sign legibility from an FDS run follows the obstructions FDS creates or
  removes (`DEVC_ID`, `CTRL_ID`, controlled `&HOLE`): a door leaf blocks
  sight lines only while FDS has it. Before, every timed obstruction blocked
  at every time. This is the default, with no option, and differs from
  FDS+Evac, which keeps the geometry of t = 0 for evacuation (per the
  FDS+Evac 2.6.0 guide, "Features of Limited Functionality"). The switch happens at the
  vismap point nearest the FDS toggle (up to half a `reroute_interval`
  early or late). The vismap cache format is 7, so existing caches rebuild
  once; runs without timed obstructions give the same arrays (#453).
- Station V0 configs (`assets/station_fahy` and `assets/station_nist`,
  `config.json` and `config_full.json`). **Station results change.** Time
  zero is first flame. The front exit `jps-exits_0` closes at 86 s
  (`closed_after_s`); agents still inside are re-routed, and the vestibule
  is not trapped. Pre-movement is uniform per Galea et al. 2008 (main hall
  25-30 s, front of house 30-35 s, back hallway 35-41 s), with both params
  set and no seed. `max_simulation_time` is 250 s (was 600 s) and
  `routing.w_queue` is 0 on both decks (`station_fahy` was 0.024).
  Sensitivities are build options, written with `--out DIR` and a
  `build_options.json` record, never committed: `--w-queue 0.024`,
  `--t-jam 71|102|none`, `--premovement zero|tracked`.
- `assets/station_fahy`: the front exit (`jps-exits_0`) moved from about 3 m
  outside the front wall to the doorway line, so a front-door closure does
  not re-route agents already outdoors. Old polygon x -1.544 .. 1.311,
  y -13.717 .. -11.951; new polygon x -1.108 .. 0.619, y -9.50 .. -9.10,
  outside the exterior doors' jambs. No other exit, spawn area, wall or
  radius moved; the exit's sign moved with it, from (-0.116, -12.834) to
  (-0.245, -9.300). Station results change.
- `assets/station_nist`: the Rear bar / dart room east edge is -6.0, the
  hand deck's value, instead of -8.0, so both Station decks use the same
  rectangle. Its area grows from 13.1 to 17.2 m2, which the 38 agents of
  `config_full.json` need; `config.json` changes accordingly (#375).
- Station deck radius: Gaussian σ 0.02 → 0.01 m (mean 0.20 m, cap
  0.23 m instead of 0.26 m). Agents with r ≥ 0.24 m stalled alone at the
  ~0.9 m doors under `WarpDriverModel` (#908; upstream
  [jupedsim#1719](https://github.com/PedestrianDynamics/jupedsim/issues/1719)),
  although the doors are wide enough. Chosen on run completion, not on
  any scored target. `assets/station_fahy` results differ from 0.8.0
  and 0.9.0-dev.
- Docs: the log-normal σ = 0.94 of the probabilistic gas threshold is
  described as a compromise between two NIST TN 1797 bin edges, not a
  fit to Purser's bands. Models › FED shows what σ = 0.35, 0.52, 0.94
  and 1.0 mean below FED 0.3 and notes that σ has no effect in the
  default deterministic mode (#148).
- The opt-in irritant slowdown uses Purser's curve (SFPE Handbook 6th
  ed., Eq. 70.11) instead of the unsourced `max(0.3, 1 − 0.7·FIC)`, and
  adds its loss to the smoke loss (Eq. 70.12) instead of multiplying,
  with a floor of 0.1 of the free speed. FIC does not incapacitate
  agents. With the option off nothing changes. The `fic_speed_factor`
  output column is the raw irritant fraction. The `fic_vs_fed_speed`
  asset uses 2 ppm acrolein so that its factor (0.714) stays off the
  floor (#147, #153).
- Docs: the irritant slowdown pages, figures and the `fic_vs_fed_speed`
  asset describe Purser's curve as an estimated concept curve, the
  additive combination with its 0.1 floor, that FIC does not
  incapacitate, and that the default smoke law's own irritancy is still
  partly counted twice (#147, #153).
- Docs: Incapacitation thresholds gains the radiant time-to-pain and
  time-to-burn equations of Wieczorek and Dembsey (2001), with their ranges
  and safety factors, and notes that ISO 13571:2012 Eqs. (7) and (8) omit
  the factors; Models › Heat says the coded radiant law is the dose
  q^1.33/D; the ASET criteria table lists the radiant limits as reference.

### Fixed

- A `--reroute-interval` below 1 s now sets the cadence of the reroute
  pass; the pass ran at most once per simulated second, so such an
  interval acted as 1 s (#660). Intervals of 1 s and more are unchanged,
  and a `RerouteConfig` interval of 0 or less is rejected.
- `AnticipationVelocityModel` runs with the same seed now give the same
  trajectories in every process: JuPedSim fills the model's `rng_seed`
  with a random number at import, and it is now derived from the run seed.
  The manifest records `agent_seeding: spawn-key-blake2b-v3`; runs of the
  other models are unchanged (#758).

- An agent whose only known exit has closed, with nothing to explore
  (`no_known_exit` `explore` or `return`), no longer waits in the closed
  exit to the end: once there it turns back and looks from the node it
  came from, then stands there if it learns nothing (#946).
- A horizontal `CELL_CENTERED=.TRUE.` slice is ranked at its cell
  centres, not half a cell higher at the upper face fdsreader reports:
  the slice nearest `--smoke-slice-height` is picked, the mismatch
  warning and the run manifest give the centre, and `init` predicts the
  same z (#942). The vismap cache format is 8, so existing caches
  rebuild once.
- `assets/station_fahy`: the rear bar / dart room spawn area reaches
  x −6.0 instead of −8.0 (17.2 m² instead of 13.2 m² for its 28 agents),
  so every registered seed 4–23 of the Station study places all 333
  agents; seeds 18, 20 and 22 stopped in placement before (#380). Start
  positions of the other 305 agents are unchanged. The 28 dart-room
  agents start in the wider area, so Station results for every seed
  differ from 0.8.0.

## [0.8.0] - 2026-10-28

### Upgrading

- `GeneralizedCentrifugalForceModel`: a deck without `mass` now runs with
  JuPedSim's mass 1, not 80 (#868). JuPedSim does not scale the wall force
  by mass, so 80 made walls 80 times weaker than the code's other
  defaults assume. Set `"mass": 80` to reproduce 0.7.0 results.
- `AnticipationVelocityModel` reads `anticipation_time` and
  `reaction_time` from `simulationParams`; it no longer reads `T` and `s0`
  (#868). A deck with `s0` other than 0.3 gets `reaction_time` 0.3 unless
  it sets `reaction_time`.
- `fic_min_factor` outside (0, 1] and `fic_alpha` below 0 (or non-finite,
  non-numeric, or a bool) are rejected with a `ValueError` naming the
  field in `TenabilityConfig`, and by `--fic-min-factor` and `--fic-alpha`
  at parse time (#404). Before, such values silently switched the
  irritant slowdown off or sped agents up. Defaults (0.3, 0.7) are
  unchanged.
- A `journeys_v2` entry in `journey_weights` without a positive numeric
  `weight` places no agents, as in the app. Before, a start area with a
  single such entry still got its journey; now its agents go to the
  nearest exit (#900).
- The shipped scenarios are now written in `journeys_v2` with several
  weighted journeys per start area, some with `"loop": true`. pyFDS-Evac
  0.7.x and earlier migrates only a start area with a single weight and
  ignores `loop`, so it reads such a file without those journeys and sends
  the start area to the nearest exit, without a warning. Run these files
  with this version or later (#900).
- A run whose crowd jams now stops when every mobile agent has stood still
  for 100 s, with `end_reason` `"deadlock"`, still incomplete (exit 2).
  Before, it ran to `max_simulation_time`. `evacuation_time` of such a run
  is now the detection time. The rule is fixed and has no option (#760,
  #706, #359, #745). Two shipped decks change outcome: `assets/Haspel` goes
  from the 900 s limit with 74 agents left to `deadlock` at 270 s, and
  `assets/station_fahy` from the 600 s limit with 1 agent left to `deadlock`
  at 145 s.
- Route costs that weigh FED now charge each node-to-node leg the mean FED
  rate along it instead of the rate at its midpoint (#725). Runs with a FED
  field can choose other routes than 0.7.0. No option restores the old rule.
- The slice-height warning now fires when the slice read lies more than
  0.2 m from `--smoke-slice-height` (was 0.5 m). A deck with only 2.0 m
  slices warns at the default 1.6 m, once per quantity and height;
  `pyfds-evac-init --check` marks those slices `!`. Add slices at 1.6 m or
  pass `--smoke-slice-height 2.0`
  ([#165](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/165)).
- An exit whose searched path is refused (FED, or τ under the gate) is now
  tried on up to two more loopless shortest paths, and keeps the best that
  passes (#185). Outcomes change only where such a path is refused:
  `ft_full_gate_detour` evacuates in 56.77 s (was 53.6 s) and
  `world100_stream_east` trajectories change. The route-cost CSV of
  `world100_stream_oval` with history on differs in 31 of 10556 rows
  (refused exits priced on a feasible path). Where most exits are refused at
  most ticks the search costs wall time: on an idle machine, with history
  off, `world100_stream_east` goes from 21.0 s to 28.8 s (+38 %) and
  `world100_stream_oval` from 23.1 s to 34.9 s (+51 %); with history on,
  23.3 s to 36.7 s (+58 %) and 25.3 s to 43.3 s (+71 %). No option restores
  the old rule.
- `pyfds-evac init` on a deck with `DEFAULT_PROPERTIES='IMO_…'` now sets a
  Gaussian speed with the mean and variance of the IMO range (0.37 to
  1.85 m/s over the ten types) and the Male or Female radius (0.16 or
  0.14 m). Before, such a line got neither and the loader defaults
  applied, so re-importing changes RSET. On a `&PERS` with a Guide or IMO
  preset, `VELOCITY_DIST=-1` now keeps the preset speed instead of the
  line's `VEL_*`, as in FDS+Evac (#712).
- The walkable area `pyfds-evac init` derives changes for decks whose
  obstructions are off the FDS grid: 54 of the 227 decks in
  `tests/init_decks.tsv` (largest: DoorAlgorithm -43.9 m², MonStairs
  +22.1 m², Haspel -14.3 m²). No deck changes its status, exit count or
  agents (#715).
- `pyfds-evac init` puts the `&EXIT`, `&DOOR` and `&ENTR` lines of an
  FDS+Evac deck on the evacuation grid as FDS+Evac does ("XB adjusted to
  mesh"), with a warning that gives the old and the new position. Before,
  the line kept the deck's position and `exits[].fds_evac_segment` only
  reported the grid position. In `tests/init_decks.tsv`, 26 of the 227 decks
  get an exit that moves (51 exits; the snapped walls above also clip the
  strips of 34 of them): the DoorAlgorithm decks' three side exits go from
  1.2 to 1.0 m, `CompTest10B` from 1.19 to 1.1 m and from 0.9 to 0.8 m,
  the twelve `FED_Test` decks' `DummyExit` from 0.5 to 0.6 m, the four
  `AssemblySpace` decks' and `CompTest2`'s exits move by 0.2 and 0.16 m,
  without changing width. A line already on
  the grid is unchanged, and so is any line in a deck with `&TRNX` or
  `&TRNY` (#715).

### Added

- `pyfds-evac init` imports the FDS+Evac `IMO_*` person types: speed uniform
  from IMO MSC.1/Circ.1238 Table 3.4, as a Gaussian with the same mean and
  variance, and the Male or Female body (#712).
- `pyfds-evac init --check-solids SIM_DIR` compares the derived walkable
  area with the solid cells of a finished FDS run and reports where they
  disagree (#715).
- `premovement_preset` sets a constant pre-movement time from C/VM2
  Table 3.3 (16 occupancy and position rows; #418).
- The route-cost CSV has a `length_outside_m` column: the length of each
  evaluated route outside the FDS slice coverage (#431).
- `"sign": false` on an exit, checkpoint or waypoint: the node has no sign
  and a discovery agent never learns it by sight (#376). Under the default
  `no_known_exit` mode `default_route`, an agent that knows no exit still
  walks its default route; under `explore`, `return` or `stay`, a run warns
  when a spawn area with no entrance and no familiarity can learn no exit.
- `metrics["deadlock"]` and the manifest `outcome["deadlock"]` (`agents`,
  `since_s`, `positions`), and the `deadlock` wording on the CLI line and
  the GUI/TUI label (#760).
- `metrics["fed_enabled"]`: whether the gas FED ran (#137).
- `assets/t_junction/config_full_no_foresight.json`: `config_full.json`
  with `"anticipate": false`, which routes on present-time smoke (#195).
- The run manifest records, per model, the height at which each FDS slice
  was actually read (`slice_heights_m`) ([#165](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/165)).
- A `journeys_v2` scenario may split a start area over several journeys by
  `journey_weights`, and a journey may set `"loop": true` to repeat its
  sequence; before, such start areas were skipped (#900).
- `pyfds-evac-convert CONFIG -o OUT` rewrites a scenario's old `journeys` /
  `transitions` / `waypoint_routing` as `journeys_v2`, the format JuPedSim
  Web reads; exit shares become weighted journeys, a patrol loop becomes
  `"loop": true`, and a start area that left the exit to the route choice
  gets no journey (#900).

### Changed

- `pyfds-evac init` places `&OBST` and `&HOLE` on the FDS mesh grid before
  it derives the walkable area, as FDS does, and warns about walls thinner
  than a cell, walls that merge, openings that close and obstructions FDS
  drops (#715).
- Docs: the absolute slice height biases results on sloped floors and
  stages; documented as a limitation (#365).
- `VELOCITY_DIST=-1` on a `&PERS` with a preset keeps the preset speed, as in
  FDS+Evac (#712).
- The shipped scenarios with journeys are written in `journeys_v2` (exit
  shares as weighted journeys, the dose-test patrols with `"loop": true`);
  their runs are unchanged (#900).
- The schroeder2020 study scenarios are written in `journeys_v2`; in the
  two-door room the route choice now picks each agent's door instead of a
  journey that listed both doors. The study page
  (`docs/study-schroeder2020.md`) shows a rerun (#900).
- `pyfds-evac init` writes `journeys_v2: []` instead of empty `journeys`
  and `transitions`; the docs describe `journeys_v2` as the journey format
  and the old shape as still read (#900).

### Fixed

- `scripts/inspect_fds.py` reports a present, all-zero extinction slice as
  clear air and says the smoke-speed model runs, instead of marking it
  missing (#326).
- `scripts/inspect_fds.py` defaults to the 1.6 m slice height `run.py`
  reads, not 2.0 m, and `scripts/run_and_plot.sh` writes its vismap cache
  into the results directory, not the FDS directory (#313).
- docs: every heat flag warns when `--enable-heat-fed` is missing, with or
  without `--fds-dir`; a test pins it (#325).
- The irritant slowdown (`--enable-fic-speed`) now ends when the sampled
  FIC falls to zero; before, an agent leaving an irritant plume into clean
  air kept its last slowdown (#142).
- The FED-disabled warning no longer promises a zero dose: a run without
  CO, CO2 or O2 reports no gas FED at all (#137).
- `assets/Haspel` evacuates in clear air: 400 of 400 agents leave by
  103 s (seed 42), where 74 of 300 deadlocked. Two checkpoints sat in
  doorways the agents then walked back from; the scenario now has no
  journeys, so pyfds-evac chooses the routes, adds the outdoor exit north
  of the building and the exhibition area's 100 agents, and turns every
  sign to face the agents (#894, #132).

## [0.7.0] - 2026-10-23

### Upgrading

- The routing key `impassable_extinction_threshold` is removed and stops
  the run at load with a `ValueError` naming the removal (#835). Delete it
  from your decks. `RouteCostConfig` positional arguments after it shift
  by one.
- A journey's allocated exit is now a preference (#854). Set
  `"allocation": "hard"` on a journey to keep the exit fixed as before.
- The Fridolf smoke-speed law defaults to A = 2; set
  `visibility_factor_c = 3` to reproduce 0.6.x results.
- The PVC decks burn with `HEAT_OF_COMBUSTION=10300` (#796); rerun FDS
  for `t_junction` and the Schröder 2015 route decks before comparing
  with 0.6.x results.

### Added

- `scripts/margin_audit.py` compares code as well as config (#187). Each arm
  takes `--base-commit` / `--head-commit` (a detached worktree with the
  locked environment, `uv sync --frozen`) and `--base-set` / `--head-set`
  `PATH=VALUE` config overrides; the paired seeds, decks and decision rule
  are those of the margin sweep. The decks `a047_pvc_h40` and
  `a047_pvc_h35` run the Schroeder additive configs on the #796 rerun FDS
  output (480 s), which reproduces the #835 experiment.
- NIST TN 1822 verification status page (`site/content/verification/nist-tn1822.md`)
  listing all 17 tests: 6 run, 4 inherited from JuPedSim, 5 out of scope, 2 not
  yet run. Verif.2.5 runs NIST's corridor at K = 1.0 1/m for both smoke-speed
  laws (`tests/test_nist_verif_2_5_reduced_visibility.py`) and Verif.4.1 runs
  NIST's far-exit layout (`tests/test_nist_verif_4_1_dynamic_exit.py`). The
  pytest marker `nist_tn1822` also selects the ISO 20414 tests that match
  Verif.2.5, 2.6, 3.1, 3.3 and 5.2; a new "NIST TN 1822" workflow runs
  them, and the README has its badge (#847).
- ISO 20414 Test 18 (walking speed in smoke) runs both smoke-speed laws on
  the standard's grid in `tests/test_iso_test_18_speed_laws.py`: free speeds
  1.0, 0.75, 0.5 and 0.25 m/s times K = 10, 7.5, 3.0 and 0.5 1/m for the
  Frantzich-Nilsson law and the Fridolf law (`speed_law="fridolf"`, Eq. 7),
  the clamp edges of both, and ten corridor runs checked against egress
  times calculated by hand. The Test 18 page documents the visibility
  constant of the Fridolf law (A = 2, the paper's value; 8 for light-emitting
  surroundings) (#841).
- ISO 20414 Test 9 (dynamic availability of an exit) runs in
  `tests/test_iso_test_9_dynamic_exit.py`: exit 1 closes after 1 s and the
  occupant leaves by exit 2 (#840). The pytest marker `iso20414` selects
  every ISO 20414 verification case (`pytest -m iso20414`); a new
  "ISO 20414" workflow runs them, and the README has its badge.
- ISO 20414 Test 11 (maximum flow at an exit) runs in
  `tests/test_iso_test_11_max_flow.py`: 100 occupants in an 8 m x 5 m room
  with a 1 m exit. With exit throttling at 1.33 p/m/s the measured flow is
  1.32 p/m/s and is asserted not to exceed the limit; without throttling the
  emergent flow is 3.78 p/m/s, reported and not asserted (#845).
- ISO 20414 Test 8 (exit route allocation) runs in
  `tests/test_iso_test_8_route_allocation.py`: 23 occupants in twelve rooms
  off a corridor, journeys allocating rooms 1-4 and 7-10 to the main exit
  and the others to the secondary one. All 23 use the allocated exit with
  rerouting off and with rerouting on in clear air, without a route switch.
  The check runs with `"allocation": "hard"` on every journey (see Changed);
  pinned occupants show the default preference.
  The allocation is user-defined; without journeys the occupants of rooms 4
  and 10 take the nearer secondary exit (#844).
- ISO 20414 Test 16 (affiliation to familiar exits) runs in
  `tests/test_iso_test_16_familiar_exit.py`: one occupant in the Test 9 room.
  Unfamiliar (`familiarity: "discovery"`) it uses exit 2 in 49 % of 61 runs
  (the split is the start position); with `entrance: "exit_2"` it uses exit 2
  in 100 % of 11 runs. The mechanism is the cognitive map, not a user-defined
  split (#846).

### Changed

- The exit a journey allocates is a preference, not a fixed route (#854, part
  of #187). An agent at a spawn area whose journeys reach one exit, in a deck
  with at least two exits and `full` familiarity, keeps the allocated exit
  unless a rival exit with an unobstructed direct route from the spawn area
  costs less than `exit_switch_anchor` (0.9) times the allocated route, at the
  opening choice and at every re-evaluation. A journey sets
  `"allocation": "hard"` to keep the exit fixed as before; any other value
  raises `ValueError` naming the journey. An opening choice that overrides the
  allocation writes a `route_history` row with the new reason
  `allocation_preference`. Rivals are visible only from the spawn area, and a
  closed allocated exit takes a rival under the default. Decks without a
  single-exit journey, `hard` journeys and agents below `full` familiarity are
  unchanged. On the ISO 20414 Test 8 layout over seeds 1-10, 1.7 agents per
  seed leave the allocated exit (1.2 at the opening choice, 0.5 by
  `shorter_path`), and the secondary exit's share goes from 0.348 to 0.422.
  The 12 golden rerouting decks are unchanged.
- The Fridolf smoke-speed law (`speed_law="fridolf"`, Python only) uses the
  paper's visibility constant A = 2 (Fridolf et al. 2019, Eq. 1,
  light-reflecting items) by default, in `visibility_factor_c`, instead of
  the FDS convention C = 3. Use `visibility_factor_c = 8` for light-emitting
  surroundings. Agents slow earlier and more: the onset (x = 3 m) moves from
  K = 1.0 to 0.67 1/m, and at a free speed of 1.0 m/s and K = 1 1/m the
  speed falls from 1.0 to 0.66 m/s. The 0.2 m/s floor, reached at K = 4.6
  1/m for a free speed of 1.0 m/s, is reached at 3.1 1/m. On the ISO 20414
  Test 18 grid (free speed 1.25 m/s) the speed at K = 3 / 7.5 / 10 1/m falls
  from 0.570 / 0.366 / 0.332 to 0.457 / 0.321 / 0.298 m/s. The default law
  (`lund`), the routing and sign visibility constants and every scenario run
  from `run.py`, the GUI or the TUI are unchanged.
- fdsreader is allowed up to 1.14 (`>=1.11.7,!=1.11.9,!=1.12.0,<1.15`) and
  locked at 1.14.0. From 1.13, `Slice.to_global()` keeps the outermost
  node row and column of the domain (fdsreader#124, #130); 1.11.7 to 1.12
  repeated the neighbouring row and column there. Sampler values are
  identical. Sign visibility changes on the upper border row (y = 13 m) and
  the east column of `t_junction/fire_2MW_PVC`, by 0.5 % at the median and
  up to 10 % (2.9 m) for the `alpha=90` sign; no visible/not-visible flag
  changes and no stored golden changes.
- The PVC decks (`t_junction`, Schröder 2015 route) use the consistent
  Osburg et al. (2025) set: soot 0.172, CO 0.063 kg/kg and
  `HEAT_OF_COMBUSTION=10300` instead of 16400, which matches the
  reaction's oxygen use at 13.1 MJ/kg O₂. `t_junction` drops its
  under-ventilated CO yield (0.150). About 1.6 times the fuel mass burns
  for the same HRR, so these fires are smokier (#796).
- Studies › Schröder 2015 is rerun with the 10,300 kJ/kg decks (30 runs
  per fire). Gate exit-E share on the main fire is 0.702 (was 0.689).
  Additive does not resolve a door-split shift on the main fire (−0.08 m;
  was −0.90 m, resolved) and its E-share change (−0.016) falls below the
  0.048 threshold; on `a047_pvc_h35` its shift (+0.28 m) is now resolved
  by a narrow margin. The changes combine the fuel with the code changes
  since 0.4.0, so they are not attributed to the fuel alone (#796).

### Removed

- The additive model's smoke must-flee rule and its routing key
  `impassable_extinction_threshold` (3.0 1/m) (#835, part of #187). Smoke no
  longer bypasses the exit-switch anchor under either cost model; only a FED
  violation does. A scenario that still sets the key stops at load with a
  `ValueError` naming the removal, as for the other removed routing keys;
  delete it. `RouteCostConfig` loses the field, so later fields move up one
  positional slot, and new manifests no longer record it in `cost_config`.
  The gate and every deck where no current exit is non-visible above
  K_ave 3.0 are unchanged, including the 12 golden rerouting decks. On the
  Schroeder 2015 route decks (additive, ten paired seeds, one parameter set)
  `rset_p95` moved from 332.0 to 335.1 s (h40) and from 369.3 to 369.5 s
  (h35), not distinct from seed noise; switches fall by 10 and 24 per run.
  FED stayed far below any limit (maximum 0.13 and 0.17), so this does not
  show the rule harmless where dose matters.

## [0.6.1] - 2026-10-21

### Changed

- fdsvismap is pinned to 0.3.3 (was 0.3.2). A slice chosen by index must
  now be horizontal and hold an extinction coefficient or optical
  density, or fdsvismap stops with a `ValueError`; the slices
  pyFDS-Evac selects already pass. Sign visibility is bit-identical to
  0.3.2 on `fed_incap_co_2000ppm`, `l_corridor/fire_1MW_west` and
  `t_junction/fire_2MW_PVC`, and fdsreader stays at `>=1.11.7,<1.12`.
  fdsvismap 0.3.3 still computes each visibility array twice (#241).

## [0.6.0] - 2026-10-21

### Upgrading

- Four `routing` keys are removed and now stop the run with a
  `ValueError` naming the removal: `fallback_return_lockout_s`,
  `fed_return_margin`, `path_switch_anchor` and `tau_return_margin`
  (#187). Delete them from your decks. `RouteCostConfig` positional
  arguments after `fed_rejection_threshold` and after
  `current_exit_discount` shift by one. Rerouting results move: a rival
  exit is refused above `fed_rejection_threshold` and above `tau_max`
  as the current exit is, and a new path to the same exit is taken
  whenever it is strictly cheaper. The `ft_full_additive_detour` and
  `ft_full_gate_detour` golden decks switch more and finish sooner.
- Python API: `RerouteConfig.exit_switch_anchor` is `float | None`
  (default `None`; read `resolved_exit_switch_anchor`), and
  `RerouteConfig()` now follows the scenario's `routing` block, so an
  invalid block raises (#187, #501). The route the all-refused fallback
  promotes keeps `rejected=True`; tell it by the `fallback: ` reason
  prefix (#187).
- Runs end differently. A run ends once the building is empty and no
  flow window is open (`end_reason` `flows_closed`, #742), or once only
  incapacitated agents remain (`all_mobile_left`, #141); both stay
  incomplete, exit status 2. Incapacitation is absorbing: an
  incapacitated agent is not steered, rerouted or counted as evacuated,
  and its exposure record ends at the collapse (#145, #593).
- A flow whose agent cannot be built (no entry stage, no exit, an
  invalid agent parameter) now stops the run with an error naming the
  distribution instead of counting `agents_not_spawned` (#753).
  `CollisionFreeSpeedModelV2` decks without the neighbour-repulsion keys
  run, with the `CollisionFreeSpeedModel` values (#757).
- Discovery runs with default-route agents give other route-history
  rows, switches and times (#743). FDS values at a point on a mesh
  border no longer depend on call history (#239).
- Developers: golden manifests recorded before 0.6.0 carry no output
  hashes and fail `scripts/golden_rerouting.py --compare` until
  re-run (#215).

### Added

- `impassable_extinction_threshold`, the additive model's must-flee
  line (route-average extinction 3.0 1/m above which a smoke rejection
  bypasses the exit-switch anchor), is a `routing` key. It was the last
  `RouteCostConfig` threshold a scenario could not set; `fallback_rule`
  stays code-level (#696). It stays inert under the gate (#187).
- The `routing` block reads three switching margins that only Python
  could set: `fed_return_margin` (since removed, see Removed),
  `exit_switch_anchor` and `path_switch_anchor` (since removed, see
  Removed; the same-exit path threshold, formerly the module constant
  `_PATH_IMPROVEMENT_THRESHOLD`), each 0.9 by default.
  `RouteCostConfig` gains `exit_switch_anchor` and
  `path_switch_anchor`. Defaults and results are unchanged; the run
  settings in the manifest list the two new fields in
  `rerouting.cost_config` (#187).
- `metrics["last_exit_time"]`, the simulated time the last agent left
  (`None` when nobody did), and the `end_reason` value
  `"all_mobile_left"` for a run that ends with only incapacitated
  agents inside. The results views, the command-line summary and the
  generated script word it as "Incomplete: all mobile agents left, N
  incapacitated inside" (#141).
- Route evaluation remembers FED-rate reads per frame and point
  (`routing.fed_rate_memo`, default on; #243), after the mesh-border fix
  #239.

### Changed

- The exit-reach test rejects an agent clearly farther than the
  tolerance from the exit polygon's bounds without a shapely call
  (#429); decisions are unchanged.
- The route the all-refused fallback promotes now stays `rejected=True`
  in `RouteCost` and in the route-cost history; its reason keeps the
  `fallback: ` prefix and `feasible` is unchanged. It was reported as
  not rejected. Readers of the `rejected` column should use the
  `fallback:` prefix to tell the promoted route from a refusal that
  ended the tick. No agent decision changes (#187).
- `RerouteConfig.exit_switch_anchor` is `float | None`, default
  `None`: unset, the run uses the cost model's `exit_switch_anchor`,
  so the `routing` key reaches the reroute pass and the closure
  re-choice; set, it overrides the key. Code that read
  `RerouteConfig().exit_switch_anchor` as 0.9 now gets `None`; the
  value applied is `RerouteConfig.resolved_exit_switch_anchor`, so read
  that instead. The manifest's `rerouting.exit_switch_anchor` records
  it (#187).
- The switching margins are range-checked: `exit_switch_anchor`,
  `tau_return_margin` (since removed, see Removed),
  `current_exit_discount` and `clean_exit_margin` must be in (0, 1],
  `tau_deadband` and `fallback_switch_margin` in [0, 1]; a
  `fallback_switch_margin` of 1 keeps the current exit between two
  refused routes unless it must be fled.
  A value outside, a bool or a non-number stops the run with a
  `ValueError` naming the key, also with `--no-enable-rerouting`
  (#187).

- `RerouteConfig.cost_config` defaults to `None`, which `run_scenario`
  replaces with the scenario's `routing` block, for the first exit
  choice, the closure re-choice and rerouting. A `RerouteConfig()`
  built by hand used the code defaults of `RouteCostConfig` and
  ignored the block; an explicit `cost_config` still overrides it, and
  `run.py`, the GUI and its Python export are unchanged. An invalid
  `routing` block now raises under `RerouteConfig()` too, as it did
  with `reroute_config=None` (#501).
- An agent that leaves its default route for another exit leaves the
  open exit that route leads to: the route-history row names it as
  `old_exit`, and the reason is the usual exit-change reason instead
  of `initial`: `exit_opened` or `learned_exit` when the new exit is
  news, else `exit_unreachable` when the default exit has no route in
  the agent's map. When the agent knows that exit and has a route
  to it, the exit anchor applies to the move, so
  discovery runs with default-route agents can give other decisions,
  `route_switches` and evacuation times. Learning the default exit
  itself stays `initial`. An agent whose default exit has not opened
  yet gets no spawn-time `default_route` row for it; a run whose
  history is then empty reports no `route_switches` (#743).
- A run whose flow agents found no free position ends once the
  building is empty and no flow window with agents still to enter is
  open, instead of running on to `max_simulation_time`. It stays
  incomplete (`success` False, `run.py` exit status 2), and its end
  time, frames, trajectory and histories end with the last agent out.
  Every other run is unchanged. The metrics and the manifest
  `outcome` record why a run stopped in `end_reason`:
  `all_evacuated`, `time_limit` or `flows_closed` (#742).
- Flow spawning retries a position only when JuPedSim refuses it (too
  close to an agent or a wall, or outside the walkable area). Any
  other error while a flow agent is built, such as no valid entry
  stage, no exit or exit journey, or an invalid agent parameter, now
  stops the run with an error naming the distribution, its source and
  the position, instead of being reported as "found no free position"
  and counted in `agents_not_spawned`. Valid scenarios are unchanged
  (#753).
- `CollisionFreeSpeedModelV2` no longer needs
  `strength_neighbor_repulsion` and `range_neighbor_repulsion` in the
  deck: each missing key takes the `CollisionFreeSpeedModel` value,
  2.6 and 0.1 m. Decks without them stopped with `AttributeError`
  (#757).
- A run now ends when every agent able to move has left and only
  incapacitated agents remain inside, with no flow window open, instead
  of running to `max_simulation_time`. `evacuation_time` is then the
  time of that step, `status` stays `"incomplete"`, and
  `agents_remaining` counts the incapacitated agents. Runs without
  incapacitation are unchanged (#141).
- `run_outcome` takes the incapacitated count as the keyword
  `incapacitated`; existing calls keep working.
- FDS slice point reads find the nearest cell with `bisect` and share one
  lookup between the gas species of a case (#242); values are unchanged.

### Removed

- `routing.fallback_return_lockout_s` and
  `RouteCostConfig.fallback_return_lockout_s`, with the
  `AgentRouteState` record `refused_switch_from` /
  `refused_switch_time_s`. The lockout was added for #458 while route
  smoke was sampled in steps that could cross a narrow plume core;
  #653 reads smoke per grid cell. Audited at c2c2081f: it bound only on
  `t_junction` with pre-movement, moved about 34 fallback switches per
  run between two refused routes (267 (278) → 303 (306) per run at
  60 s pre-movement, 195 (201) → 196.5 (200) at 30 s) and delayed about
  100 returns per run from within 10 s to 11–12 s; exit shares, FED and
  RSET were unchanged in every seed at 60 s pre-movement and shifted
  within seed noise at 30 s, and `l_corridor`, `world100` and the
  clear-air decks were identical. No behavioural evidence supports
  a time lockout. A scenario that still sets the key stops with a
  `ValueError` naming the removal; delete the key (#187).
- `routing.fed_return_margin` and `RouteCostConfig.fed_return_margin`
  (0.9), with the `_fed_limit` margin: a rival exit is now refused for
  dose above `fed_rejection_threshold`, as the current exit is. The
  margin was inert on every fire deck, where no route dose came near 1
  (largest 0.18). On the targeted decks that put a rival's dose in
  (0.9, 1.0], removing it lowered exposure (FED p95 2.83 → 2.11 and
  2.53 → 2.11, agents at FED >= 1 from 20.5 to 7.3 and 14.2 to 6.7 per
  run on the hold and rise decks) at the cost of more `fed_reroute`
  switches (0.01 → 0.51 per agent), 3 to 5 s of RSET and, on the rise
  deck, about 15 returns per run: it kept agents on a lethal route
  rather than a near-threshold one. This is a finding about the margin on those
  decks, not a safety assumption. `RouteCostConfig` positional
  arguments after `fed_rejection_threshold` shift by one. A scenario
  that still sets the key stops with a `ValueError` naming the removal;
  delete the key (#187).
- `routing.path_switch_anchor` and `RouteCostConfig.path_switch_anchor`
  (0.9): an agent now moves to a new path to the same exit whenever its
  `rank_cost` is strictly below the walked path's, where it had to be
  below 0.9 of it. On the oval deck, `better_path` switches per agent
  rose from 0.098 to 0.289, with no change of outcome and 0.09 m less
  walked per agent. The `ft_full_additive_detour` and
  `ft_full_gate_detour` golden decks switch more (0 to 13 and 18 to 21
  switches) and evacuate sooner (48.33 to 44.5 s and 58.18 to 53.6 s).
  It was the last `RouteCostConfig` field, so no positional argument
  shifts. A scenario that still sets the key stops
  with a `ValueError` naming the removal; delete the key (#187).
- `routing.tau_return_margin` and `RouteCostConfig.tau_return_margin`
  (0.8): a rival exit is now refused above `tau_max`, as the current exit
  is, where it was refused above `tau_max * 0.8` = 4.8. The margin was
  inert on every audit deck (236 paired runs identical in every metric).
  It bound 10 to 160 times per run, on rival routes with `tau` in
  [4.8, 6), but never changed a decision: `current_exit_discount` and
  `tau_deadband` decide before it can. The exposure-gate figure now
  shows one budget. `RouteCostConfig` positional arguments after
  `current_exit_discount` shift by one. A scenario that still sets the
  key stops with a `ValueError` naming the removal; delete the key
  (#187).

### Fixed

- Incapacitation is absorbing. An incapacitated agent no longer takes
  its desired speed when its pre-movement delay ends (#145), is no
  longer steered, rerouted or removed at an exit, and so is not counted
  as evacuated (#593), and is not sampled again: `fed_history` ends at
  its `incapacitated=True` row, and `fed_history_samples`, `fed_max`,
  `heat_fed_max`, `route_switches` and `fds_outside` no longer count
  rows after the collapse. At its collapse the agent moves to the
  direct-steering journey, so JuPedSim cannot remove it at an exit; a
  removal of an incapacitated agent stops the run with a
  `RuntimeError`. An agent JuPedSim has already listed as removed in a
  step has left and is not incapacitated in that step (#141, #145,
  #593).
- A point on the border between two FDS meshes is read from the first
  subslice that covers it, in subslice order, instead of the subslice
  the sampler used last, so a point read depends on frame and point
  alone (#239). Interior points are unchanged.
- Tests: the audit of the test suite (#816, PRs #822-#831) records
  weak tests and their fixes in `tests/AUDIT.md` for gas FED, heat,
  smoke speed, route cost, the route graph search, the routing policy,
  rerouting and the cognitive map. `scripts/mutation_check.py <area>`
  injects recorded defects, runs that area's tests and lists the
  survivors; it is run by hand, counts a mutant as killed only when
  pytest exits 1 with a failed test and reports any other nonzero exit
  as invalid. Survivors now have hand-calculated tests, among them
  `tests/test_route_cost_hand_values.py`,
  `tests/test_route_graph_hand_values.py`,
  `tests/test_route_reroute_hand_values.py` and
  `tests/test_cognitive_map_hand_values.py`. `hypothesis` joins the
  `dev` dependency group; `tests/test_fed_properties.py` checks that
  the gas FED rate is non-negative, monotone in each gas and additive
  in duration. `tests/test_rerouting_hand_checks.py` checks four
  rerouting goldens by hand (#810). `tests/golden/README.md` lists
  every stored expected output with its tag and regeneration command
  (#810). A pull request that changes a golden or snapshot needs a
  `Golden re-record:` section in its description, checked by
  `scripts/check_golden_rerecord.py` and
  `.github/workflows/golden-rerecord.yml` (#810). The flow-spawn test
  uses an id the run lacks for unknown stages, as JuPedSim's stage
  counters are not reset per simulation (#769). Results are unchanged.
- Golden harness: `scripts/golden_rerouting.py` runs the decks from a
  detached worktree of the recorded commit, exits unless `pyfds_evac`
  and `run.py` are imported from it, and records the sha256 of every
  output file in the manifest; `--compare` fails on missing or
  mismatching hashes (#215). `scripts/margin_audit.py` runs the
  switching-margin audits of #187 and reports the mean walking time per
  agent. Results are unchanged.
- Internal: every coefficient in `smoke_speed.py` and each gas-FED
  value in `fed.py` is named once; the breathing-zone height 1.6 m is
  read from `HUMAN_SMOKE_HEIGHT_M`; `RouteCostConfig` reads the Lund
  speed-law coefficients from `smoke_speed`; the mode branches of
  `route_graph.py` sit in the mode policies; the model-builder defaults
  in `scenario.py` are classified and an unused function is removed
  (#187, PRs #767-#774, #784-#786, #790, #793, #795). Values and
  results are unchanged.

### Documentation

- Testing guidelines (`docs/TESTING_GUIDELINES.md`): what each kind of
  test can prove, oracles, and the rules for re-recording goldens
  (#810). Scientific software design principles
  (`docs/DESIGN_PRINCIPLES.md`), linked from the development guide.
- README section "How pyFDS-Evac is built" and `AI_USAGE.md`: who is
  scientifically responsible, how the software is built and reviewed,
  and that nothing calls an AI service at runtime.
- Models › Movement: each JuPedSim movement model's mapping, defaults,
  results and deadlock behaviour, with a choice of model (#706, #745,
  #359).
- Routing: the gate's smoke claims are scoped to the additive model,
  as only a FED violation bypasses the exit-switch anchor under the
  gate (#750); the FDS+Evac door factors and margins are corrected
  against `evac.f90` (#187); the tau-first ranking order is recorded as
  decided (#187); the #124 return counts are dated to their commits.
- The sources of the two additive smoke thresholds: Jin (1997) for
  `visibility_extinction_threshold`, and no empirical source for
  `impassable_extinction_threshold`, with Jin and Yamada (1989) and
  Frantzich and Nilsson (2003) cited (#516, #371). Defaults are
  unchanged.
- DIN 18009-2 on the ASET page and in the limits, RSET and
  fds-sampling pages (#800); smoke yield under vitiation and the
  conditions of K_m (#798); `HEAT_OF_COMBUSTION` in Your FDS case
  (#799) and the PVC value the decks use (#796); why the heat dose
  defaults to convective (#223); `premovement_offset_s` as the fire
  pre-burn setting, with the FRA 2022 study.
- Incapacitation as an absorbing state in the limitations, outputs,
  usage, concepts, how-to and front-end pages (#141, #145, #593).

## [0.5.0] - 2026-10-11

### Upgrading

- Rerouting runs on FDS smoke give different results: route smoke is
  read once per grid cell (#653). Results also move with checkpoints,
  now reached inside their polygon (#69), radii other than 0.2 m
  (#408), detours and same-exit `better_path` switches, now walked as
  priced (#445), and agents behind their route's origin under FED
  (#171). A route that must be fled always loses (#128), and journey
  decks price `capacity_agents_per_s` (#394). The first FDS case gets
  99 of 150 out instead of 93, and `assets/station_fahy`'s
  `w_queue = 0.024` now sends 34.8 % through the front door against
  Fahy's 52.9 %; retune `w_queue` if you calibrate against it.
- Placement: Gaussian radii are clipped to the spacing bound (#709),
  flow spawns and overlapping areas keep twice the larger radius from
  placed agents (#710, #402), and `flow_schedule` and the percentage
  modes place what they ask for (#390, #436). `pyfds-evac init` writes
  the `&PERS` torso radius, 0.12–0.16 m; re-import to get it (#699).
- A journey that no entry in `transitions` names is refused at load;
  add the transitions, or `"journeys": []` for an export with
  `journeys_v2` (#504). An over-fast flow, a bad flow window or an area
  JuPedSim cannot fill stops the run with one line naming the
  distribution (#118, #390, #508); catch `SpawnCapacityError`, not
  `AgentNumberError` (#702). `init --check` can fail on a deck it
  passed (#705).
- Exit schedules run without rerouting and write a route history (#395).
- Scripts that parse the output: `smoke_reroute` counts only exit
  changes smoke caused, the others have their own reasons (#92);
  `metrics["route_switches"]` counts switches per agent and can be 0
  (#733); `metrics["flow_spawns_deferred"]` replaces the per-step
  `Flow spawn attempt failed` lines (#710); `nearest_pbz` is the grid z
  (#687). With rerouting the GUI shows `N route-history rows (M
  switches)` (#730).
- fdsreader is pinned to `>=1.11.7,<1.12`; an existing `<CHID>.pickle`
  is no longer read (#716).

### Added

- The FDS coverage warning names the frame (#26): when part of the
  walkable area lies outside the FDS slices, it ends with the bounds of
  the walkable area and of the FDS domain. When more than half of it
  lies outside and swapping x and y, shifting the walkable area onto the
  domain, or both would leave at most 1 % of it outside, it names that
  as a possible explanation
  (`With x and y swapped, ...`, `Shifted by (dx, dy) m, ...`). The run
  manifest records the end-of-run count of samples outside as
  `fds_outside`. Results are unchanged; outside the slices agents still
  read ambient air and clear sight.
- `pyfds-evac --scenario DIR` prints one warning before the run when
  `DIR/import_report.json` says `runnable: false`, with the report's
  `not_runnable_reasons` (#701): `pyfds-evac: warning:
  import_report.json marks this scenario not runnable: ...`. The run
  continues, since the folder may have been fixed by hand after `init`.
  A missing or unreadable report prints nothing.
- `RouteCostConfig.fallback_rule` (#696), an experimental code-level
  option with no scenario key, CLI flag or GUI control. `"tau"` (the
  default) keeps the lowest-tau rule when every route is refused.
  `"hold"` keeps the agent's exit between refused routes, unless the
  current route must be fled (#128). Default results are unchanged.
  The run manifest's `cost_config` gains `"fallback_rule": "tau"`.
  #696 stays open as a documented finding: on `t_junction` the default
  still sends agents past the burner.
- Two GitHub issue forms: a deck import problem (the deck, the
  `pyfds-evac init` command, its output and exit code) and a validation
  case (source, setup, measured quantities with uncertainty, data
  availability) (#700).

### Changed

- In a scenario with neither journeys nor transitions, a spawn area
  whose agents JuPedSim cannot all place raises `SpawnCapacityError`, a
  `ValueError`, with JuPedSim's error as `__cause__`, instead of
  `jupedsim.distributions.AgentNumberError` (#702). Code that caught
  `AgentNumberError` must catch `SpawnCapacityError` or `ValueError`.
- `pyfds-evac init` writes a `radius` for FDS+Evac decks: the mean
  torso radius of each `&PERS` type, 0.12–0.16 m (Adult 0.15, Male
  0.16, Female 0.14, Child 0.12, Elderly 0.15), instead of leaving the
  0.2 m default (#699). Results of re-imported decks change; scenarios
  imported before keep 0.2 m until they are imported again. Some
  imported decks, such as `HUT_Library` and `imo/CompTest9a`, can still
  deadlock at doors and narrow gaps in some seeds (#706).
  `import_report.json` gives, per `&PERS`, the FDS+Evac three-circle body
  (R_d, R_t, R_s) and the radius taken from it, instead of "body size not
  mapped". A `&PERS` that sets `DIAMETER_DIST` gets 0.5 · `D_TORSO_MEAN`
  · mean diameter / `DIA_MEAN`; one with only a positive `DIA_MEAN`, a
  constant body in FDS+Evac, gets max(`DIA_MEAN`/2, 0.05) ·
  `D_TORSO_MEAN` / `DIA_MEAN`; any other gets no radius and a warning
  (#699). `DoorFlowExample.fds` now imports as runnable: its 100 agents
  fit the spawn area at 0.15 m, not at 0.2 m.
- GUI results: the rows of the route-history and route-cost CSVs say
  why a file is missing from what the run did, read from the result's
  `run_settings` (rerouting on or off, smoke-blind, an exit schedule),
  not from the form's rerouting switch (#730). Missing or partial
  `run_settings` give no reason. A history written with rerouting
  reads `N route-history rows (M switches)`, with switches counted as
  `metrics["route_switches"]` (#733); one written by an exit schedule
  without rerouting reads `rerouting off; N exit-schedule rows`.
- Tests: `tests/test_routing_decisions.py` replaces the frozen copy of
  the earlier router (`tests/_legacy_routing.py`) and pins ranked
  routes, decisions, smoke and FED samples and cache entries of the live
  code in snapshots under `tests/golden/routing_decisions/`; regenerate
  with `PYFDS_EVAC_REGEN_GOLDEN=1` (#466). The golden-deck child
  process puts the checkout under test first on `PYTHONPATH` and stops
  when `pyfds_evac` comes from elsewhere (#721).
  `tests/test_exit_throughput.py` checks an exit's capacity at 1 and 2
  agents/s (#355). `from_routing_params` takes its defaults from
  `RouteCostConfig` (#151), and the `evac.f90` line citations in
  `route_graph.py` point at the FDS 6.7.6 copy in `materials/` (#207).
  Results are unchanged.

### Fixed

- `metrics["route_switches"]` counts route switches, not route-history
  rows (#733). Per agent, it counts each later time step whose decision
  changes the agent's target, or its path to an exit it holds (a row
  with an old exit). An agent's first decision and repeated rows in one
  time step are not counted, and reasons are not read: an `initial` row
  that turns an agent on its default route to another exit counts, one
  to the exit it already walks to does not. The key is still written
  whenever the history has rows, so it can now be 0:
  `assets/t_junction` under seed 42 with rerouting has 298 rows (150
  `default_route`, 148 `initial`) and reported 298; it now reports 0.
  The GUI run summary and the verification harness use the same
  definition, so the GUI's switch count changes too.
- `load_scenario` and the run refuse a journey that no entry in
  `transitions` names, with an error naming the journey (#504). Agents
  on it had no route and stood still, without a warning; the
  `--print-summary`, `--export-only` and GUI upload paths now stop on it
  too. Only journeys that place agents are checked: one that lists a
  distribution of the deck and a stage to walk to. A journey of exits
  only, or of a distribution only, places nobody and needs no
  transitions; decks without distributions use no journeys. The error
  reads `Journey(s) 'J' list stages but no entry in 'transitions' names
  them, so their agents would never move: ...`. Add the transitions
  between the journey's stages, or, for an editor export that also
  carries `journeys_v2`, set `"journeys": []` so the editor's journeys
  are used. No shipped deck has this shape; 24 of the 55 scenario ZIPs
  of jupedsim-web-community (`82404ee`) do, 23 of them with
  `journeys_v2`.
- The per-agent steering state stores the agent's radius (#408). It was
  read with a 0.2 m default but never written, so stage reach
  (radius + 0.5 m of the target point) and target clearance (0.8 times
  the radius from a stage's edge, for next-stage and reroute target
  points) used 0.2 m whatever the agent's radius. Results change for
  agents whose radius is not 0.2 m, including decks imported by
  `pyfds-evac init` since #699 (0.12–0.16 m) and decks with a sampled
  `radius_distribution`. Of the rerouting goldens (darwin-arm64) only
  the six `tj_*` decks (`t_junction`, 0.15 m, one checkpoint) move:
  evacuation times change by -0.36 to +1.11 s, all 30 agents still get
  out. The `heat_default` verification baseline (0.15 m) moves by up
  to 12 mm in `x`/`y`, its FED values do not. Clear-air runs of the
  shipped decks: `station_fahy` (Gaussian radius, seed 420) still gets
  331 of 333 out at 600 s together with #709, on other trajectories
  (330 with this change alone); `l_corridor` and `schroeder2015_route`
  end 0.03 s later; `t_junction` and `schroeder2020_room` end with the
  same counts and times; decks with 0.2 m are unchanged. In the first
  FDS case (`t_junction`, 2 MW PVC fire, seed 42) 99 of 150 agents get
  out instead of 100, FED max 0.23 instead of 0.24.
- The set-up with journeys passes each exit's `capacity_agents_per_s`
  to route pricing (#394). It was dropped, so the queue term priced
  every exit of a journey deck at the 1.3 agents/s default
  (`routing.default_exit_capacity`). Only runs with `routing.w_queue`
  > 0 change. No shipped deck sets `capacity_agents_per_s`, so no
  golden or asset result moves.
- A Gaussian radius draw no longer exceeds the radius placement spaced
  for (#709): agents could start overlapping. The spacing bound now has
  one definition, `agent_params.max_agent_radius`, read by the run and
  by `pyfds-evac init`'s capacity check. Gaussian radii are clipped to
  b = min(max(`radius` + 3 × `radius_std`, 0.1), 1.0) m instead of
  [0.1, 1.0] m. A draw beyond mean + 3σ (0.135 % of agents) becomes b;
  the draws, the other radii, every v0 and every position stay the same
  for a seed. Of the shipped decks only `station_fahy` uses a Gaussian
  radius: at its default seed 420 one radius goes from 0.2656 to 0.26 m,
  and the run can diverge from that agent's first contact on. A deck
  with `radius` + 3 × `radius_std` below 0.1 m is now spaced for 0.1 m.
- Route smoke no longer jumps as an agent walks across a narrow plume
  (#653). It was sampled every `sampling_step_m` (2 m in the shipped
  decks) from the agent's position, so samples slid on and off a plume
  narrower than the step: on a 1 m band at K = 10 /m, route tau went
  from 0 to 18.0 when the agent moved 0.1 m, where the plume's optical
  depth is 10.0. An FDS extinction field is now read once per grid cell
  the route crosses, at points fixed to the grid, as FDS+Evac
  `See_door` does; the band reads 9.7–9.9 from every position. A
  route crossing meshes of different spacing is read on each mesh's
  own grid. `k_ave_route`, `tau_route`, `k_max_route` and `k_leg_max`
  in the route-cost history move, and with them route choices and
  switches. On the FDS golden decks (seed 42), `l_corridor_gate` goes
  from 19 switches (8 straight returns) to 9 (none) and 69/31 to 63/37
  agents per exit, `l_corridor_additive` from 99/1 to 68/32 and 145.1 s
  to 170.0 s, `t_junction` from 4 switches to 1 and 14/83 to 17/80,
  `world100_stream_oval` from 8 switches to 13 (two of them path
  refinements to the same exit) and 95/25 to 90/30,
  `world100_stream_east` from 85/4/31 to 86/4/30; evacuated counts do
  not change. In the first FDS case (`t_junction`, 2 MW PVC fire, seed
  42) 99 of 150 agents still get out. `sampling_step_m` keeps its value
  in every deck, but now applies only to fields without a grid
  (`ConstantExtinctionField`, test fields) and to stretches of a route
  outside the FDS slice; those runs and clear-air runs are unchanged.
  The FED rate of the walk dose (#171) is still sampled every
  `sampling_step_m`.
- Scheduled exits work in runs without rerouting (#395). At each
  one-second check, only an agent whose route ends at a closed exit, or
  at one not open yet, chooses again, once for each closure, scored as
  its opening choice: on the map it
  holds, without the queue term, with the smoke at that time, or in
  clear air when smoke-blind. An agent that knows no open exit takes
  the default route to the nearest open exit on foot; with every exit
  closed it waits. Nobody re-decides when an exit opens, which differs
  from FDS+Evac, whose door choice keeps running. A flow-spawned agent
  on a JuPedSim journey is refused in these runs too. A scenario with
  `open_from_s` or `closed_after_s` now runs with `--smoke-blind` and
  with `--no-enable-rerouting` (and `run_scenario` without a
  `RerouteConfig`) instead of stopping with "need rerouting". Imported
  FDS+Evac decks with `TIME_OPEN` or `TIME_CLOSE`, such as the
  `HUT_Library` decks, the `OpenFloorOffice` decks and `DoorAlgo2_A`,
  run without rerouting. Such runs return and write a route history
  (`--output-route-history`) holding the rows of these re-choices:
  `exit_closed`, `initial` (exit not open yet) and `default_route`.
  Runs without a schedule are unchanged. Runs with rerouting and a
  schedule move the same, and an exit that has not opened yet gives the
  same rows as before, but rows for an exit that has closed
  (`closed_after_s`) change in two ways: a closure row of an agent that
  followed its default route has `old_exit` = the closed exit instead
  of empty, and a closure onto a gate fallback route is labelled
  `exit_closed` instead of `fallback`.
- A checkpoint now counts as reached when the agent's centre is inside
  its polygon, as well as within the agent radius plus 0.5 m of its
  random target point (#69). An agent deep inside a large checkpoint,
  such as the 3x3 m boxes of `t_junction` and `l_corridor`, used to
  walk on to the target point first. Arrival is never later than
  before on the same trajectory. Exits keep their polygon rule; spawn
  areas walked to on patrol and speed zones keep the point rule. An
  agent that spawns inside a checkpoint on its route reaches it on its
  first step: in the `fed_incap_*` decks 4 m² of each of the four
  first 4x4 m checkpoints lies in the spawn area. The unused
  `inside_since`, `reach_penetration` and `reach_dwell_seconds`
  entries of the per-agent steering state are removed. Checkpoint
  arrivals come earlier, and crowd interaction then moves individual
  agents either way. In the first FDS case (`t_junction`, 2 MW PVC
  fire, seed 42) 100 of 150 agents get out instead of 93; its clear-air
  run stays at 144/150. Decks without checkpoints (all `init` imports,
  the ISO decks, exit-only decks) and `station_fahy`, whose checkpoint
  circles lie inside the 0.7 m reach disc, are unchanged.
- Reading FDS output no longer writes to or deletes from the FDS
  directory (#716). fdsreader 1.11.7 writes `<CHID>.pickle` next to the
  `.smv`, deletes a pickle it cannot read, and deletes it when caching is
  off, so runs, the GUI smoke view, `--inspect-fds` and the scripts
  changed the user's case folder. pyFDS-Evac now opens every case, also
  through fdsvismap, with fdsreader's cache off and its pickle path
  redirected, and restores both settings afterwards. An existing pickle
  is left as it is and no longer read; each open parses the `.smv` and
  slice headers again, 0.1–0.4 s on a 64-mesh case with 768 slice
  files (0.01 s from the pickle). Results are unchanged. fdsreader is
  now pinned to `>=1.11.7,<1.12`, the versions this was checked on.
- A route switch is labelled by what caused it, not `smoke_reroute` for
  every change of exit (#92). An agent that switches in clear air to a
  nearer exit, or to one it has just learned, logged a smoke reroute.
  In the route history (`--output-route-history`,
  `result.route_history`) `smoke_reroute` now counts only the exit
  changes smoke caused; the others are `fed_reroute`, `exit_opened`,
  `learned_exit`, `congestion`, `shorter_path`, `exit_unreachable` or
  `resume`. Scripts that count `smoke_reroute` as "any change of exit"
  must count these too. Trajectories, exit choices and times are
  unchanged. Outputs lists the values; Routing in practice lists them
  with their order of precedence and how a cause is credited.
- An agent now leaves a route whose predicted dose is lethal, as the
  routing docs promise (#128). Under the gate, a route over both the FED
  and the `tau` limit reports `tau ...` and lost the must-flee bypass;
  when every route was refused, a lethal current exit with the lowest
  `tau` was held. Must-flee now reads the limits a route breaks, the new
  `RouteCost.violation_kinds` (default `()`), instead of the rejection
  reason, and the all-refused fallback orders a route the agent must
  flee behind every route it need not flee. The `rejection_reason` text
  and the CSV outputs are unchanged. No shipped deck changes: the
  largest route FED in their outputs is 0.565, below the limit.
- An agent behind its route's origin node is charged the dose of its
  walk back to the origin (#171). The first segment's dose is charged
  pro rata to what is left of it, a share capped at 1, so that stretch
  carried no dose although its smoke and time were counted. It is now
  charged at the mean FED rate sampled along it at the decision time,
  over the walk's pace; the candidate search weighs the walk to each
  first node the same way. `fed_max_route` in the route-cost history
  rises for such an agent in runs with a FED field; under `additive`
  the route cost rises by `w_fed` times that change, so near-tied
  choices can change. Agents on or ahead of the origin, and runs
  without a FED field, are unchanged.
- `pyfds-evac init --check` drops a slice that FDS culls, with the exact
  bounds of FDS `READ_SLCF`: outside every fire `&MESH` (all of `PBX`,
  `PBY` and `PBZ` count), or a `MESH_NUMBER` naming a mesh that does not
  hold it or no fire mesh. The check gives the status it gives without
  that slice and prints `dropped &SLCF line N (…): REASON, so FDS writes
  no such slice`; before, it ranked the slice at the deck's z and could
  pass (#705). The cull applies to `&TRNZ` decks too. `MESH_NUMBER`
  counts the fire meshes only, as the FDS 6.7.6 fire run does, and
  `PBX` or `PBY` with `PBZ` is a vertical line, as fdsreader reads it.
  On a deck with evacuation meshes (FDS 6.7.6), a horizontal slice that
  only touches a mesh in x or y is reported as unreadable: FDS keeps it
  there at zero width, and fdsreader then reads no horizontal slice.
  `--check` can therefore fail (✗, exit 3) on a deck it passed; no
  tracked deck changes. `import_report.json` gains
  `recommendations.slices_dropped`.
- The deck parser computes `MULT` copies as FDS does, `(XB + DX0) +
  I*DX`, so the check compares the doubles FDS uses (#705). The
  walkable area, exits and obstructions use these coordinates rounded to
  1e-9 m, so faces that `MULT` copies leave a few ulp apart coincide:
  such a seam between mesh rows could split the walkable area in two and
  leave no agents placed. No tracked deck's `init` output changes. The
  rounding closes such seams up to coordinates of about 2e6 m; at
  larger ones, such as UTM northings (~5e6 m), one ulp exceeds 0.5e-9 m
  and a seam can remain.
- `pyfds-evac init` reads a deck as an FDS+Evac deck only when it has a
  `&MESH` with `EVACUATION=.TRUE.`. An `&EVHO` in a plain deck is cut out
  of the derived walkable area and keeps the `SURF_ID='OPEN'` exits;
  t_junction with an `&EVHO` lost both exits before (#688). Other
  FDS+Evac namelists in a plain deck are reported as ignored.
- `pyfds-evac init --check` ranks slices at the z the run ranks them on:
  the grid node FDS writes each at (the nearest cell face, the top of
  the cell for `CELL_CENTERED`, only in `MESH_NUMBER` if given), the
  lowest across meshes, as fdsreader reads it. On tracked output at
  z = 2.0 m it named PBZ 1.6 where the run reads PBZ 2.5 (#687). Lines
  print that z, with the deck's z when it differs. `nearest_pbz` under
  `recommendations.slices` in `import_report.json` is that z, no longer
  the deck's: on a 0.5 m grid a deck `PBZ=1.6` now reads 1.5.
- On a plain deck, `pyfds-evac init` reports an `&EVHO` without `XB` as
  invalid, not as off the floor, and names the `&EVHO` records when they
  cover the whole walkable area, which ended in exit 1 with only
  "walkable area (derived:deck) is empty". The fire-surface advice also
  offers an `&EVHO` over the surface, in a copy of the deck (#688).
- In a scenario with neither journeys nor transitions, a spawn area
  whose count is within the capacity estimate but where JuPedSim cannot
  place every agent, for example a narrow area, stops `pyfds-evac
  --scenario` with one line, exit 1, instead of an `AgentNumberError`
  traceback (#702): `pyfds-evac: error: Distribution '<id>': could not
  place the N requested agents (...). The capacity estimate ~C is an
  upper bound. ...`. Results do not change.
- In a scenario with journeys, a spawn area whose agents JuPedSim
  cannot all place stops `pyfds-evac --scenario` with the same line and
  exit 1, instead of a traceback ending in `Exception: CRITICAL: Failed
  to place agents ...` (#508). `run_scenario` raises
  `SpawnCapacityError` with JuPedSim's error as `__cause__`. An agent
  that JuPedSim refuses to add at set-up, with or without journeys,
  stops the run with `pyfds-evac: error: Distribution '<id>': JuPedSim
  could not add an agent to the simulation (...).` and exit 1;
  `run_scenario` raises `AgentInsertionError`, a `RuntimeError`.
  Results do not change.
- `pyfds-evac --scenario DIR --export-only`, with or without
  `--print-summary`, reported a spawn area that asks for more agents
  than its capacity estimate as `Agents: ~N` and exited 0. It now prints
  the run's line, `pyfds-evac: error: Distribution '<id>': requested N
  agents but area can hold at most ~C. ...`, and exits 1 (#508). It
  counts as the run does, `percentage` of the capacity estimate by
  percentage and `number` otherwise (#436), and the whole walkable area
  for a deck without spawn areas. A count within the estimate that
  JuPedSim cannot place is still found by the run only. It also refuses
  the flow windows the run refuses, too short or too fast (#390).
- Two spawn areas that overlap but are not the same polygon, with or
  without journeys, could place agents of one within a body width of
  the other's, and the run stopped with `AgentInsertionError` (#402).
  An area that overlaps one placed before it, in deck order, is now
  seeded around the agents already there, so agents of the two keep
  `distance_to_agents` (twice the larger radius) apart. The area placed
  first and every area that overlaps none keep their positions; the
  counts and capacity estimates do not change. When the agents already
  placed cut the free part of an area into pieces, the agents are shared
  among the pieces by their capacity; when the pieces cannot seat them
  all, or nothing is left free, the run stops with `SpawnCapacityError`.
  Flow-spawned agents keep the same spacing, see #710 below.
- A flow-spawned agent (`use_flow_spawning`, `flow_schedule`) now keeps
  twice the larger radius from every agent already in the run, as the
  agents of overlapping spawn areas do (#710). It used to be checked
  only by JuPedSim's `add_agent`, which refuses closer than the model's
  own limit, and measures to where the others stood at the start of the
  last time step: the sum of the two radii for the collision-free speed
  and anticipation velocity models, the radius of the agent added for
  `SocialForceModel`, an ellipse spacing for
  `GeneralizedCentrifugalForceModel`, nothing for `WarpDriverModel`. A
  flow of 0.15 m agents into an area where 0.3 m agents wait could
  enter 0.48 m from one of them instead of 0.6 m, and under
  `WarpDriverModel` on top of one. A flow that finds no free position
  waits as before; instead of a `Flow spawn attempt failed` line at
  every step it is counted in
  `metrics["flow_spawns_deferred"]`, and the run ends with one line per
  such flow: `Flow spawning: '<id>' found no free position at N steps
  between t=A s and t=B s; K of its M agents did not enter`. A
  candidate that JuPedSim refuses anyway is still handed to it, since a
  refusal uses up an agent id; so runs where no agent entered too close
  are placed as before, ids included, except under
  `GeneralizedCentrifugalForceModel`, whose refusal is not mirrored and
  whose agents can be numbered differently. `l_corridor` and the three
  flow configs of `t_junction` (seeds 1 and 42) add the same agents at
  the same times and positions, with the same ids and metrics, but for
  one agent of `t_junction/config_full.json` under seed 42, run in clear
  air (without its fire): at t = 222 s it entered 0.296 m from another agent, where 0.3 m is kept now, and
  enters at the next free position. Of the rerouting goldens only
  `ft_full_gate_detour` and `ft_full_additive_detour`
  (`SocialForceModel`, a 0.2 m flow) move: 5 of their 30 agents entered
  0.19 to 0.37 m from another, now none closer than 0.4 m; all 30 still get
  out, at 58.18 s instead of 54.39 s and at 48.33 s instead of 48.35 s.
- An applied route is walked as it was priced (#445). A route is priced
  from the node the agent last left, through the node after it. When
  the agent's current target was further along the new route, the agent
  kept walking to it: it stayed on a leg the gate had refused
  (τ > `tau_max`), and the same `better_path` switch was logged again at
  every re-evaluation. The agent now heads for the node after the one it
  last left. This holds for every kind of switch, exit changes included.
  Results change for runs with same-exit `better_path` switches, and
  for any rerouting run in which an agent switches to a route that
  reaches its current target by a detour: the agent now walks the
  detour. On the golden decks only `better_path` switches are affected.
  On the golden deck `ft_full_gate_detour` (darwin-arm64) the
  evacuation time goes from 49.43 s to 54.92 s and the `better_path`
  rows of `route_history.csv` from 24 to 17.
- A spawn area whose key does not start with `jps-distributions_`, such
  as `"room"`, can now head a journey. It was kept as a journey stage
  and the run stopped with `JourneyDescription.__init__(): incompatible
  constructor arguments ... Invoked with: [-1]` (#409). Journeys,
  routing variants, the per-agent path state and the `Route:` line of
  `--print-summary` now take every key of `distributions` as a spawn
  area, whatever its name. Results with `jps-distributions_<n>` keys do
  not change.
- In a scenario with journeys, a spawn area with a flow schedule and
  initial agents (`initial_number`) stopped the set-up with
  `KeyError: 'distribution_journeys'` instead of placing those agents
  on the spawn area's journeys (#118). The set-up also no longer turns
  every error of a spawn area into `Warning: Error processing
  distribution ...` and skips it: only coordinates that make no valid
  polygon, such as a self-intersecting one, are skipped that way, as
  `--export-only` does. Coordinates that are not numbers, such as
  `[null, 0]`, count as such a polygon. A flow-spawning area
  (`use_flow_spawning`) on a journey that asks for more agents per
  second than the area holds now stops the run with `ValueError:
  Distribution '<id>': flow rate of ... exceeds area capacity ...`, as
  a deck without journeys does; before, the area was skipped with a
  warning and its agents never spawned. Any other error while setting
  up a spawn area also stops the run. No shipped asset is affected.
- A spawn area's `flow_schedule` and `initial_number`, written by
  `Scenario.set_flow_schedule()` or by hand, never reached the run,
  which spawned `number` agents over `flow_start_time`–`flow_end_time`
  instead, while `--print-summary` counted `initial_number` plus the
  scheduled agents (#390). The run now places `initial_number` agents at
  the start and adds each window's agents over that window, with and
  without journeys; `--print-summary`, `--export-only`'s capacity check
  and the run count the same agents, and the summary lists each spawn
  area's initial and scheduled agents. The setter and the run read a
  schedule with one normaliser, which also refuses times that are not
  finite (`"nan"`, `"inf"`), a start below 0, a `number` that is not a
  whole number (`2.7`, `0.5`), entries that are not objects and a
  schedule that is not a list, with a `SpawnConfigError`, a
  `ValueError`, that names the distribution; the CLI prints it in one
  line, also for `--print-summary` and `--export-only`, and
  `--show-config` lists it, with an over-full spawn area, under
  `Errors:` and exits 1. `initial_number` without a schedule, and
  `number` in a percentage mode, are neither read nor checked. Results
  of such scenarios change; no shipped asset, example or documented
  scenario sets `flow_schedule`. A window that starts below 0 or has no
  agents now stops the run with a `ValueError` naming the distribution,
  as `set_flow_schedule()` did; the run had clamped the start to 0 and
  dropped the window. The scheduled agents' candidate positions are
  drawn from their own streams (`flow_positions`, `flow_shuffle`),
  apart from the initial agents'. Each window is kept as written, also
  below the 0.1 s that `flow_start_time`–`flow_end_time` is stretched
  to; one shorter than `number` × 0.01 s, too short to add one agent
  per time step, stops the run with a `ValueError`.
- `distribution_mode: "by_percentage"` ignored `percentage` for agents
  placed at the start and placed `number` agents, as `by_number` does
  (#436). It now fills the spawn area to `percentage` of its capacity
  estimate, ⌊estimate × percentage / 100⌋ and at least 1, with and
  without journeys, as flow spawning by percentage already did; `number`
  is not read. `--print-summary`, `Scenario.list_distributions()` and
  `--export-only`'s capacity check count the same agents; for flow
  spawning by percentage the views counted `number` before. In a 6 × 6 m
  area at the default 50 % and radius 0.2 m it places 71 agents instead
  of 10. Results of such scenarios change; no shipped asset, example or
  documented scenario uses the percentage modes. A `number` beside a
  percentage mode is no longer read, so `--export-only` no longer
  reports it as over-full. `fill_area` and `until_full` also place
  `percentage` of the capacity estimate; they default to 100 % and
  treat the count as an upper bound: they place as many agents as fit
  up to it, without an error, and the run reports how many
  (`Distribution '<id>': fill_area placed N of at most M agents`,
  `ScenarioResult.fill_placement`, the closing summary line). With or
  without journeys, exact counts are placed before the fill modes,
  whatever the deck order, and a fill mode takes what they leave.
  `by_percentage` stays exact.

### Documentation

- Model comparison: the FDS+Evac body is a torso circle R_t and two
  shoulder circles R_s inside an enclosing circle R_d; there is no head
  circle (#699).
- How-to "How do I place checkpoints?": what a checkpoint is to the
  software (node point, target point, arrival inside the polygon),
  drawing one at a door, wiring with and without `transitions`,
  clearance from walls and the visibility grid, crowds at narrow doors
  (#359, #706) and a checklist (#100). Routing states that crossings
  pruned automatically are walked: in a deck without journeys every run
  takes the first route on the pruned graph. Scenario JSON, Models ›
  Routing and Wayfinding state arrival inside the polygon (#69), and
  Create a scenario states that journeys without transitions are
  refused at load (#504).
- Every page that quotes behaviour or numbers changed in 0.5.0 is
  updated, and the studies whose numbers moved are rerun at
  `c619a046`. The first FDS case gets 99 of 150 out instead of 93, FED
  max 0.23 instead of 0.27; its figures, ASET table, example data and
  TUI screenshots follow. Routing pages describe per-grid-cell smoke
  sampling (#653), the dose behind the origin (#171) and `hold` with a
  measured `tau`/`hold` table (#696); `assets/station_fahy`'s
  `w_queue = 0.024` now gives a front-door share of 34.8 % against
  Fahy's 52.9 %.
- How-to › With and without the fire is rerun (320 runs). With
  smoke-aware routing (arm R), 100 % of the agents take the far exit A
  with no pre-movement, 51 % with 30 s and 3 % with 60 s, against 80 %,
  19 % and 0 % in 0.4.0. With no pre-movement R's RSET is later than
  U's in 13 of 20 seeds (sign test p = 0.26), against 19 of 20
  (p < 0.001) in 0.4.0.
- Studies › Schröder 2015 is rerun (100 runs). Under the gate the exit-E
  share on the main fire is 0.689 (was 0.642). Clear-air shares are
  unchanged, while exit times move by up to 22.3 s, since the deck's
  radius is 0.15 m (#408).
- Verification › Familiarity is rerun. On the 0.05 m reference grid
  four agents deadlock in CP1's door (seed 420), so criterion 4 fails
  there. Over seeds 1–30 a doorway deadlock ends 12 of 120 runs instead
  of 4; a bisection puts the change at #726 (#359). Criterion 6 fails
  on both halvings, 0.1 → 0.05 m and 0.05 → 0.025 m, and passes on both
  without the deadlocked runs. The reference grid is unchanged.
- Limitations: the stage-reach entry (#661) is removed, fixed by #408;
  #359 and #706 are planned for 0.6.0 and #454 stays open; a new entry
  states that dense head-on counterflow can lock under the default
  `CollisionFreeSpeedModel` (#745); the doorway-deadlock rates without
  journeys are rerun.

## [0.4.0] - 2026-10-09

### Upgrading

- Agents that know no exit follow the default route instead of
  exploring. Set `"no_known_exit": "explore"` to keep the 0.3.1
  behaviour; it needs rerouting on (#610).
- Runs with route foresight (`anticipate`, on by default) in a smoke
  field that changes in time give different results (#650). Between
  two refused routes `fallback_switch_margin` compares `tau`, and a
  switch straight back waits `fallback_return_lockout_s` (10 s) (#458).
- A spawn area without `number` places `simulationParams.number`, else
  10 agents, not 100 (#567). SocialForceModel runs read
  `sfm_body_force` as the body force and pass friction as 0 (#611,
  #635). `VisibilityModel.clear_air()` uses a 0.25 m grid; pass
  `cell_size_m=0.5` for the old one (#115).
- Spawn values out of range, booleans and conflicting `v0` aliases stop
  the run with a `ValueError` that names the key (#612, #649).
- `pyfds-evac --scenario` reads `simulationParams.smoke_slice_height`;
  GUI, TUI and Python runs do not apply it (#632).
- Scripts that parse the output: `Route switches: N` is now
  `Route history rows: N`; the exit history has a column `exit_in_map`;
  the route history has rows with reason `default_route`, and a first
  choice is `initial`, not `smoke_reroute` (#610).
- `scripts/generate_walkable_from_fds.py` takes only `-o` and
  `--z-band`, whose default is now the evacuation-mesh slab; its other
  options are removed (#505).
- Vismap caches are rebuilt once (format 6, #510).

### Added

- `pyfds-evac init DECK.fds` starts a scenario from an FDS deck. It writes
  `config.json`, `geometry.wkt` and `import_report.json` to
  `<deck stem>_scenario/` next to the deck (`-o DIR` picks another folder),
  prints a short summary and the next steps, and exits 0 when runnable, 3
  when written but not runnable or an input was dropped at error level, and
  1 on an error, with nothing written (#605, part of #606, #632).
  - An FDS+Evac deck keeps its `&EXIT`, `&DOOR`, `&EVAC`, `&EVHO`, `&ENTR`
    and `&PERS` records for one floor. Detection plus reaction becomes one
    pre-movement delay with the same mean and variance, and no agent
    starts before the earliest FDS+Evac start.
  - A plain FDS deck gets exits from `SURF_ID='OPEN'` vents on the outside
    of its meshes, or from `--exit`, and a flagged placeholder of 100
    agents unless `--agents` is given.
  - `import_report.json` lists every input that was imported, inferred,
    approximated or dropped, with its deck line; `-v` prints all of it.
  - The walkable area is derived inside the package, so `init` works from
    an installed wheel: the union of the floor's mesh footprints, whose
    edge is a wall, minus the `&OBST` records in the walking band less
    their `&HOLE` cuts. Only the parts that hold a spawn area, or without
    one an exit, are kept, and `import_report.json` lists the others.
    `--walkable FILE.wkt` replaces the derived polygon.
    `scripts/generate_walkable_from_fds.py` is a thin wrapper that writes
    the same polygon. The script now takes only `-o` and `--z-band`, an
    absolute band whose default is the evacuation-mesh slab or 0.1 to
    1.8 m above the lowest mesh; `--half-cell`, `--min-hole`, `--plot`
    and `--report` are removed, and the polygon follows the importer's
    rule (#505).
  - A plain deck's floor is made of the meshes that reach the walking band;
    a mesh of another storey is reported, not joined. An `&EVAC` area is
    clipped to the walkable area before its agents are shared out.
  - A spawn area that asks for more agents than the run admits (the
    runtime's packing estimate) makes the scenario not runnable, with the
    area, the capacity, the requested number and what to change.
  - An FDS+Evac deck's walkable area is the union of its floor's main
    evacuation meshes, whose boundary is a wall; only `&EXIT` and `&DOOR`
    records leave it (`walkable.source` is `derived:evac-mesh`). Touching
    evacuation meshes of one floor are reported, a `COUNT_ONLY` exit is
    listed as a counter, and a point or line `&EVAC` is named as the reason
    when no agents can be placed (#672).
  - A point or line `&EVAC` becomes a 0.6 m band across its zero-width
    axis (a 0.6 m square for a point), clipped to the walkable area; its
    agents are placed at random in it, and `import_report.json` records the
    expansion per group as `zero_width_expansion` (#675).
  - An `&EXIT` or `&DOOR` keeps the deck's position; where FDS+Evac would
    move it to its evacuation grid, `import_report.json` gives that
    position as `fds_evac_segment`. A dropped exit's message says whether
    its strip is empty (with the distance) or below the 0.1 m minimum width,
    and a deck whose every exit is below it is named as using exits only
    as flow-field targets (#673).
  - `--floor MESH_ID` imports another floor of an FDS+Evac deck,
    `--floor-z Z` sets a plain deck's floor level (default: the lowest
    mesh z), `--z-band LO HI` the height band whose obstructions block
    walking, `--exit-depth D` the depth of an exit strip on the room side
    (default 0.5 m), and `--no-fds` leaves `--fds-dir` out of the printed
    run command.
- `pyfds-evac init DECK.fds --check` checks a deck before FDS runs and
  writes nothing (#604). At the smoke slice height `init` writes, with the
  run's selection rule (horizontal slice, nearest z, first declared on a
  tie), it fails (exit 3) when the extinction-coefficient slice (no
  `SPEC_ID` or `SPEC_ID='SOOT'`), a CO, CO2 or O2 volume-fraction slice, or
  `&TIME T_END` is missing; vertical slices do not count. It reports the
  optional FED gases, `TEMPERATURE` and `INTEGRATED INTENSITY` slices, the
  effective `DT_SLCF` and absent simple-chemistry yields. Exit 1 when the
  deck cannot be read. `--smoke-slice-height Z` checks another height.
  - A plain `init` runs the same check after choosing the floor, prints
    it (also when the walkable step then fails) and records it in
    `import_report.json` (`recommendations.slices`, additive keys, and
    `recommendations.slice_check_ok`). It never changes `config.json` or
    the exit status. The check replaces the old slice listing, which read
    `PBZ` only and counted `TEMPERATURE` as needed.
- Scenario key `distributions.<id>.parameters.no_known_exit`: what an agent
  does while no exit is reachable in its map. `default_route` (default, the
  FDS+Evac counterpart) follows the journey, or without one the exit nearest
  on foot; `explore` (frontier, patrol), `return` and `stay` are opt-in and
  never walk to a stage absent from the map. The opt-in modes need rerouting
  and are refused with `--smoke-blind`, before a CLI, GUI or TUI run (D33,
  #610, #91).
- Exit history rows carry `exit_in_map`, and the run metrics count
  `agents_left_by_unknown_exit`, the agents that left by an exit absent from
  their map. `pyfds-evac`, `run.py` and the GUI log print `Agents that
  left by an exit not in their map: N` when N is above 0 (#610).
- The route history gains the reason `default_route`: an agent with no
  known exit gets one row at spawn with the exit it is sent to. Outputs
  and Routing in practice list the reason (#610).
- `tests/test_init_deck_sweep.py` runs the deck importer of
  `pyfds-evac init` on the 227 tracked decks (the FDS+Evac guide decks,
  the `assets/` and `artifacts/` decks) and pins each deck's exit status,
  walkable area, exit and agent counts, reason and `config.json` hash in
  `tests/init_decks.tsv`, and its exit polygons in
  `tests/init_deck_exits.json` (#606).
- `--force` lets `pyfds-evac init` overwrite an output folder that holds a
  `config.json` it did not write; without it, such a folder is refused
  (#632).
- Scenario key `simulationParams.smoke_slice_height` [m]: the absolute FDS
  slice height of a run. `pyfds-evac init` writes the floor level plus
  `HUMAN_SMOKE_HEIGHT`. `--smoke-slice-height` overrides it; a run that
  samples elsewhere logs a warning. A bad value stops the run with a
  one-line error (#632).
- Scenario key `distributions.<id>.parameters.premovement_offset_s` [s]:
  a fixed delay added to every drawn pre-movement time, with and without
  journeys. It needs `use_premovement: true` (#632).
- The 182 input decks of the FDS+Evac guide in `assets/fds_evac_guide/`,
  copied unmodified from tkorhon1/FDS-Evac-Guide at a pinned commit, as
  reference input for the deck importer. They are GPL-3.0-only and are
  excluded from the wheel and the sdist. A test fails when a deck is
  changed, added or removed (#633).
- `REUSE.toml`, `LICENSES/` and `NOTICE` declare the license of every
  file: MIT by default, GPL-3.0-only for the guide decks and the NIST
  software notice for `materials/evac.f90`. CI checks this with
  `reuse lint` (#633).
- A clear-air visibility build logs a warning when its cell size is not
  smaller than the thinnest wall of the walkable area, with the wall's
  estimated width and location: such a wall may hold no cell centre and
  let sight through. The check is a heuristic: it is meant to find walls
  attached to the outer boundary and thin parts of larger obstructions,
  and to pass over rounded corners, bevels and wedge tips. The run's
  visibility settings record the width and the verdict as `thin_wall_m`
  and `thin_wall_warning`; `--show-config` predicts both from the
  scenario's geometry with the same function, prints them as resolved
  values and lists the warning under "Setup warnings". No warning does
  not prove that every wall blocks sight: parts shorter than one cell are
  not reported. A junction of walls of different widths is measured per
  wall, and the width reported is that of the thinnest wall (#115).
- `scripts/release_check.sh --keep` keeps each page's run outputs in
  `<report>.work/` and the files the documented commands regenerate in
  `<report>.changed/`, instead of removing them on exit (#697).

### Changed

- `pyfds-evac`, `run.py` and the GUI log print `Route history rows: N`
  with `--output-route-history`, instead of `Route switches: N`. N is the
  number of rows of the file, `initial` and `default_route` rows
  included, not the number of route switches: the first FDS case prints
  161, of which 150 are `default_route` rows written at spawn.
  `examples/first_fds_case.py` prints "route history rows by reason"
  instead of "route changes" for the same count (#697).
- Route foresight (`anticipate`, on by default) reads every smoke sample
  at the time the agent would reach it, counted from the agent's position,
  instead of each leg at the time the agent reaches its start, counted from
  the route's origin node (#650; refs #171). The first leg starts where the
  agent stands and was read at the decision time, so a route's optical
  depth jumped when the agent passed a node: on `tj_full_gate_fallback`
  route A fell from tau 72 to 0 as agents passed the checkpoint, and they
  switched onto it and back. Every run with anticipation in a field that
  changes in time moves; runs with `anticipate = false` and runs in a
  field constant in time are bit-identical. The FED rate is still one
  sample per leg, read at the leg's midpoint at the time the agent reaches
  the leg's start. Ten of the fifteen CI scenario snapshots
  move; `tj_full_gate_fallback` and the S4 rerouting arms now run with
  `anticipate = false`, and S4 gains an arm on the spawn-time choice under
  foresight. FDS decks: `l_corridor_gate` goes from 58 to 17 switches
  and from 40 to 8 exit reversals, 5 of them within 2 s (28 before); the
  oscillation near a smoky door (#124) is reduced, not removed.
  `t_junction` goes from 3 to 5 switches, all fallback, and still
  evacuates 93 of 150; `world77` from 0 to 1. Anticipation has no
  FDS+Evac counterpart.
- `tests/test_familiarity_no_journey.py` bounds the rate of doorway
  deadlocks (#359) instead of requiring every agent out: at most 4 of 30
  runs of 5 agents and 5 of 20 runs of 20 agents may end with up to 4
  agents left, and any other incomplete run fails. Since #250, nothing
  breaks such a stand up under `explore`; the measured rate is 5/150 and
  5/60, and the Wayfinding page lists it as a limitation. The test is
  marked `slow`.
- An agent that knows no exit no longer explores by default; it follows the
  default route (see `no_known_exit`). `familiarity_test_discovery`,
  `familiarity_test_no_journey`, `blind_spawn_discovery` and `world_100` set
  `explore`. In the first FDS case 93/150 agents get out instead of 70/150,
  82 of them by an exit not in their map (#610).
- **API change:** `run_scenario` on a deck whose distribution sets a
  non-default `no_known_exit` and without `reroute_config` (rerouting off or
  `smoke_blind`) now raises `ValueError` naming the distribution; so do
  `--no-enable-rerouting` and `--smoke-blind` with such a deck (D33, #610).
  Pass a `RerouteConfig`, or drop the key to run on the default.
- The nearest exit of a spawn area without a journey is measured on foot
  through the walkable area, not in a straight line (#610).
- An agent's first choice of a known exit is logged as `initial`, not as a
  `smoke_reroute` away from an exit it never knew, and is adopted at once
  (#610).
- `pyfds-evac --scenario` takes the slice height from the scenario's
  `smoke_slice_height` when `--smoke-slice-height` is not given, and says
  so. A scenario without the key runs as before (#632).
- `pyfds-evac --help` lists `pyfds-evac init` among its examples (#606).
- SocialForceModel friction is passed to JuPedSim as 0, with a warning
  when a deck declares `sfm_friction` above 0. JuPedSim 1.4.2 applies
  the wall friction with the wrong sign (jupedsim#1677). The clamp goes
  once a JuPedSim release with that fix is pinned (#635).
- A spawn area that leaves out `number`, `radius` or `v0` takes
  `simulationParams.number`, `.radius` or `.v0`, else 10 agents, 0.2 m
  and 1.25 m/s, with and without journeys. Without journeys it took the
  `simulationParams` value, else the first spawn area's value, else a
  built-in count of 100; with journeys it ignored `simulationParams`.
  The built-in count for a deck without spawn areas drops from 100 to
  10; `simulationParams.number` still sets it. No shipped deck changes
  (#567).
- `VisibilityModel.clear_air()` and `scripts/animate_cognitive_map.py
  --cell-size` default to a 0.25 m grid, as `--vis-cell-size` does,
  instead of 0.5 m. A Python caller that relied on the 0.5 m default
  gets a finer grid, a build about four times slower, and walls 0.25 to
  0.5 m wide that may now block sight; pass `cell_size_m=0.5` to
  keep the old grid (#115).
- Scenario key `routing.fallback_switch_margin` (default 0.2) now
  compares optical depth `tau` instead of the worst extinction
  `k_max_route`. Between two refused routes, under both cost models, an
  agent leaves its exit, except for the existing must-flee override,
  only for a rival whose `tau` is strictly more than the margin lower
  (`tau < current × 0.8` by default) and differs from it by more than
  1e-9; equality keeps the exit, also when both `tau` are 0. The same
  rule replaces the travel-time anchor and the clean-route bypass
  between two refused routes, which kept agents on a route with three
  times the smoke. Configs that set the key still load; its effect
  changes. In the S4 T-junction the four agents just inside the smoky
  arm now turn back (8 → 12 switches). CI references move: four
  fallback cases and the `tj_full_gate_fallback` and
  `tj_discovery_gate_ramp` snapshots on both platforms. In the latter
  agent 29 turns back late and is still in the building at the 60 s
  horizon. Some returns to an abandoned exit remain; part of them come
  from foresight that samples each leg at one instant (#650). The
  `t_junction` FDS deck moves too: 1 → 3 switches; agent 21 now leaves
  by exit B instead of A, and agent 22 by A instead of B (#458).
- New scenario key `routing.fallback_return_lockout_s` (default 10 s;
  0 turns it off). After an exit switch between two refused routes, a
  switch straight back to the exit just left, again between two refused
  routes, waits this long. A feasible route on either side, a must-flee
  hazard and a third exit are never blocked. Before #650, on the
  `t_junction` FDS deck the 2 m route smoke sampling stepped over a
  narrow plume core and swung agent 22's tau past the margin and back:
  B → A at 48 s, A → B at 50 s. The lockout keeps the agent on A; the
  sampling resolution is tracked in #653. No CI reference, S4 count or
  other FDS deck checked (`l_corridor_gate`, `world100_stream_east`,
  `world100_stream_oval`) moves. A negative or non-numeric value stops
  the run (#458).

### Fixed

- A spawn area asked for more agents than it can hold stops
  `pyfds-evac --scenario` with one line, exit 1, instead of a traceback
  (#692): `pyfds-evac: error: Distribution '<id>': requested N agents but
  area can hold at most ~C. ...`. The message names the distribution key
  (before: its index) and, when several distributions share one polygon,
  all of them. The error is `SpawnCapacityError`, a `ValueError`, on both
  placement paths (with and without journeys). Results do not change.
- `pyfds-evac init` no longer says an exit "0.100 m wide" is below the
  0.1 m minimum exit width. A dropped exit's width gets the decimals it
  needs to read as below the minimum (0.0999 m), up to the full float for
  a width short of it only by floating-point noise, as in
  CorridorFlowExample (0.09999999999999964 m) (#682). Which exits are
  dropped does not change.
- On a plain FDS deck, `pyfds-evac init` no longer advises excluding a
  fire surface from the walkable area "with &EVHO": an `&EVHO` turns the
  deck into an FDS+Evac deck, and t_junction then lost both exits. It now
  advises rerunning `init` with `--walkable FILE.wkt`, a walkable area
  without the surface (agents then neither spawn nor walk on it), or, to
  keep it walkable, cutting a notch around it from the edge of the spawn
  polygon in `config.json`. FDS+Evac decks keep the `&EVHO` advice (#683).
- Route foresight no longer stops a run that passes the FDS horizon
  check (#666). With `anticipate` on (the default) and without
  `--allow-fds-horizon-hold`, a leg foreseen past the last FDS frame
  raised `FdsHorizonError` mid-run: t_junction with `fire_2MW_PVC`
  (300 s of output, a 300 s run) stopped at 295.6 s. A foreseen time is
  now held at the last frame, and the run logs it once. Samples at the
  agent's own time keep the horizon check. Runs with the hold flag are
  bit-identical when the slices routing reads share their last frame, as
  in every reference deck: foresight is held at the earliest last frame of
  those slices, where the flag holds each slice at its own.
- An exploring agent no longer turns back at the door of the only exit
  (#250, #387 a duplicate). A stage completes within 0.7 m of a random
  point in it, which can be short of where the next sign is legible.
  Before a patrol leg, the agent now walks until the node's routing point
  lies within its radius and looks from there; an exit or frontier it
  learns there is taken. The look writes no route-history row and leaves
  the patrol rotation unchanged. Only runs that patrol change: the
  `bs_discovery_gate_west` golden snapshot evacuates 10/10 by 29.0 s
  instead of 9/10 at 60 s, with no `wander` row. `default_route` and full
  familiarity runs are bit-identical.
- Arriving at a node teaches the leg just walked, and its reverse where the
  graph has one (#468).
- The SocialForceModel builder reads `sfm_body_force` (default 120000,
  JuPedSim's) as the body force *k* and passes it as `body_force=`. It
  used to pass `agent_strength` (2000) as *k* and `agent_range` (0.08)
  as the friction, through the deprecated `bodyForce=`.
  `sfm_obstacle_scale` reaches the per-agent `obstacle_scale` (default
  2000). Negative, non-finite or non-numeric `sfm_body_force`,
  `sfm_friction` and `sfm_obstacle_scale` raise `ValueError`. The run
  manifest records the effective values under `sfm`. Shipped decks in
  clear air and every documented number are unchanged; the
  `ft_full_gate_detour` and `ft_full_additive_detour` golden snapshots,
  with contact under synthetic smoke, are regenerated (#611).
- `--show-config`, the TUI and the GUI report a distribution whose
  `desired_speed`, `desired_speed_distribution` or `desired_speed_std`
  differs from its `v0*` key, with the error the run stops on. They used
  to accept the deck. The check,
  `pyfds_evac.core.agent_params.check_speed_aliases`, does not import
  JuPedSim; runs are unchanged (#612).
- A spawn area's own `number`, `radius` and `v0` are read as the
  `simulationParams` values are: numeric strings are converted, a
  boolean is not a number, `number` must be 0 or more and `radius` finite
  and greater than 0. A spawn area's `v0` must be finite and 0 or more
  (0 for agents that stand still); `simulationParams.v0` stays above 0.
  `simulationParams.number` below 0 and a boolean `simulationParams`
  value are rejected too. A value out of range stops the run with a
  `ValueError` that names the key, and the distribution for a spawn
  area's own value (`desired_speed` when the deck set that alias). A
  spawn area's own `null` is unset and takes the deck-wide default, as a
  deck-wide `null` does; it used to stop the run with a `TypeError`. A
  boolean used to be read as 1 or 0, a numeric string `v0` or `radius`
  failed inside pyFDS-Evac with a `TypeError`, and NaN or negative
  values were accepted or failed later without naming the key. No
  shipped deck changes (#649).
- `Scenario.summary()`, `Scenario.plot()`, `Scenario.list_distributions()`
  and the TUI's agent count show the count the run places for a spawn
  area without `number`, `simulationParams.number` else 10, instead of 0
  or `?`. An invalid `simulationParams.number` raises the run's
  `ValueError` in the `Scenario` views; the TUI shows `?`. The defaults
  move to `pyfds_evac.core.agent_params`, which does not import JuPedSim;
  runs are unchanged (#647).
- A distribution whose `parameters` is a JSON-encoded string, which the
  initialisers read, now works as the object form. The discovery check
  behind `--show-config`, the TUI and every CLI or GUI run, the
  familiarity and `entrance` lookup of `run_scenario`,
  `Scenario.summary()`, `plot()` and `list_distributions()`, and the
  TUI's agent count stopped with an `AttributeError`, and the string's
  `no_known_exit` was ignored. `Scenario.set_agent_params()`,
  `set_agent_count()` and `set_flow_schedule()` store the parsed object.
  An unparseable string, `null`, or a value that is not an object
  (`"[]"`, `"42"`) reads as no parameters everywhere, the initialisers
  included; the fallback initialiser stopped on `null`, and both on an
  encoded non-object, with an `AttributeError` (#644).
- Sign visibility from an FDS run no longer stores a time point past the
  end of the FDS output when `--reroute-interval` does not divide `T_END`;
  the last stored point is `T_END`. It now raises `FdsHorizonError` only
  more than one FDS output interval past the end, the window the setup
  check and the smoke and FED samplers use, so a run the setup check
  accepts no longer fails mid-run in sign visibility. The vismap cache
  format goes from 5 to 6, so existing caches are rebuilt once (#510).
- Routes that tie exactly for a discovery agent no longer rank in an
  order that depends on `PYTHONHASHSEED`: the agent's known subgraph is
  built in sorted order, so an exact tie goes to the alphabetically
  first exit. Full-familiarity agents keep the scenario's order (#199).
- Under the gate, route optical depths `tau` at most 1e-9 apart rank as
  equal, so travel time decides. Round-off such as 1e-19 against 4e-15
  used to decide the order, and with it whether the exit-switch anchor
  was asked at all. Neighbouring ties form one group; within it, travel
  time, path length and then the candidate order decide, never the raw
  `tau`. Three FDS decks move, each from a tie with |Δtau| ≤ 1.6e-12:
  `t_junction` goes from 0 to 1 switch, one agent of `l_corridor_gate`
  first picks the near exit (far exit 28 → 27 agents), and agents 5 and
  6 of `world100_stream_east` take another exit. CI goldens and snapshots
  are unchanged (#452).

### Documentation

- The page "Start from your own FDS case" (Getting started) checks
  and imports two plain FDS decks and an FDS+Evac guide deck with
  `pyfds-evac init`, and Usage lists what the importer derives, its
  constants, its messages and the fields of `import_report.json` (#606).
- Verification › Familiarity and Wayfinding in practice restated at
  `828ae8c3`: no patrols or turn-backs since #250, and criterion 6 is the
  30-seed grid study of #168 (passes from 0.05 to 0.025 m on this sample,
  where the 90 % interval of the P90 change reaches +10 %; fails from 0.1
  to 0.05 m because of #359 deadlocks); figure captions match the
  regenerated figures (#463, #637).
- Verification scripts `scripts/verification/familiarity_grid_study.py`
  and `familiarity_grid_analysis.py` rerun and judge the #168 grid study
  (#168, #637).
- `site/data/examples.toml` takes an optional `results_note`, shown under
  the commit on the example's page (#463).
- Limitations lists the open defects 0.4.0 ships with: sight lines through
  cells outside the FDS meshes hide signs (#454), doorway deadlocks under
  `explore` (#359), reevaluation intervals below 1 s act as 1 s (#660),
  stage reach uses a 0.2 m radius (#661), `init --check` ranks slices on
  the deck's z (#687), and `&EVHO` turns a plain deck into an FDS+Evac
  deck (#688). Usage and Models › Routing state the 1 s floor of
  `--reroute-interval`.
- The tie order of discovery agents is no longer listed as depending on
  `PYTHONHASHSEED` (#199, fixed by #643).
- The assets page states what S4 asserts: at least 12 of 20 agents switch
  without anticipation, and at least 17 of 20 take the clear exit at spawn
  with it (#458, #650).
- The steering-pass profiling on Models › Routing is dated to `4f859bf5`
  (#665), and the FDS+Evac guide is cited as "Evac 2.6.0-draft"
  throughout.
- Fundamentals › Seeing and using exit signs states the waypoint method
  of Börger, Belt and Arnold (2024, Eqs. 2-10), the steps from seeing a
  sign to following it (SFPE Handbook, 6th ed., Ch. 65), and the
  detection, reading and following studies with their settings and
  values. "Seen" is Jin's obscuration threshold (#315).
- Models › Wayfinding defines a legible sign as one barely seen at the
  visibility distance (Jin's seeing threshold, C = 3); its words or arrow
  need not be readable. A Deviations bullet states that the model treats
  a seen sign as understood, and the #173 limitation states that the
  30 m default lies outside Jin's data. The FED_DOOR_CRIT notes say that
  only the form of Jin's law is borrowed; dated review notes carry
  errata instead of rewrites (#287).
- Fundamentals › Visibility cites McGrattan and Merci (SFPE Handbook,
  6th ed., Ch. 40, Eq. 40.22, p. 1206) for C = 3 and C = 8, next to the
  FDS User's Guide and Mulholland (2002) (#640).
- Models › Wayfinding lists sign photometry as a limit: the luminance,
  size and contrast of a sign, the ambient light and light scattered into
  the line of sight enter only through C. A figure shows the
  sign-legibility test step by step for sign B of `t_junction`
  (`fire_2MW_PVC`, t = 20 s) from the run's VisMap, with the equation
  numbers of Börger et al.; the extinction slices it reads are tracked in
  `scripts/figures/data/` so the docs workflow regenerates it (#652,
  #654, #655).
- Studies › Schröder 2015 is rerun at `9c820e0f` (100 runs, seeds 1-10).
  On the main fire the exit-E share is 0.642 under the gate (was 0.614)
  and 0.452 under the additive model (was 0.457), with Δy = −1.08 m
  (−1.53, −0.62) (was −0.85 m). The gate mechanism is rewritten: since
  #650 every route is refused for the first hall agents at 130-134 s, the
  fallback wave follows at 151-155 s, and exit E re-paths via door B at
  152-156 s. The no-fire and smoke-blind arms are unchanged. The
  figures, the GIF (median seed now 5) and the alt texts are regenerated
  (#650, #697).
- How-to › With and without the fire is rerun at `9c820e0f` with 320
  runs (#697). C, U and S are unchanged. With smoke-aware routing
  (arm R), 80 % of the agents take the far exit A with no pre-movement,
  19 % with 30 s and none with 60 s, against 100 %, 88 % and 86 % in the
  earlier runs. The page reports the cause as a finding: with
  pre-movement both routes are refused before anyone walks, and since
  #458 the lower optical depth decides, which picks the shorter route to
  exit B past the burner. R's largest max FED rises from 0.17 to 0.24.
  Whether this rule is right is open (#696).
- Every example result is re-run or re-checked at `9c820e0f`, and no
  page carries "Not re-checked for 0.4.0." any more: the walkthrough,
  RSET ensemble, ISO Tests 18 and 19, heat radiometer, Schröder 2020
  (160 runs), `cognitive_map_memory` and the first FDS case. ISO Test 19
  now gives the occupant's spawn as (4.92, 4.68) m, the position since
  #385; FED values and stop times are unchanged. The first FDS case
  names fdsvismap 0.3.2 and explains its 161 route-history rows (#697).
- The Terminal UI page's screenshots are recaptured on the `t_junction`
  `fire_2MW_PVC` output (93 of 150 out), and the Review screen now lists
  the O2 threshold, FIC off and the visibility time step (#697).
- The landing page badge shows the released version, read from
  `pyproject.toml`, instead of "Alpha" (#641).

## [0.3.1] - 2026-10-06

### Removed

- The unused agent-parameter builders and second speed sampler in
  `core.scenario`. Runs never called them; spawning uses
  `core.simulation_init`. Results are unchanged (#569).

### Fixed

- `create_agent_parameters` raises `ValueError` naming an unknown
  `model_type` and the accepted ones. It used to return collision-free
  speed model parameters, so a misspelled model type silently ran a
  different model (#570).
- The plan-view frame recorder of the terminal UI gets a frozen copy of
  the run's incapacitated agents, not the run's own set, so it cannot
  change who is incapacitated. Frames and results are unchanged (#561).
- A SocialForceModel deck whose `simulationParams` omits
  `relaxation_time`, `agent_strength` or `agent_range` runs with 0.5,
  2000 and 0.08 for the missing keys, the values already used without
  simulation parameters. It used to crash, report a spawn area that is
  too small, or spawn no flow agents. An error other than a failed
  placement while spawning agents on a journey keeps its own type
  instead of being reported as a placement failure (#568).
- `--show-config` exits 1 on a scenario whose `routing.cost_model` names no
  route cost model, which every run rejects; the GUI rejects such a
  scenario at upload and submit, and the terminal UI lists it in Review
  (#571).
- The exported `run.py` gives `replay_exits` as an absolute path, so a
  script run from another folder still replays the exits, and a script
  written by the terminal UI no longer says it came from the GUI (#558,
  #576).
- A blank FDS folder is left out of the equivalent CLI command instead of
  becoming the current folder (#557).
- Terminal UI:
  - Save and Copy command right after an edit include that edit (#559).
  - Save, Copy command and Show Python refuse while a field does not
    parse, and name the field; they used to write the default value
    (#619).
  - The Recent tab keeps entries whose scenario or FDS folder is gone,
    dimmed and labelled with what is missing; `Delete` removes the
    highlighted entry, and two long paths no longer look the same
    (#600).
  - Checks are described in words instead of rule IDs (D3, D17, ...);
    the JSON output keeps the IDs (#573).
  - "Open docs page" opens the Terminal UI page (#575), and no redraw
    runs after the app closes (#602).
- Web GUI: decimal fields no longer ask for a keypad without a decimal
  point (#552), and units keep their case in the uppercase form labels,
  e.g. "(m)" instead of "(M)" (#348).
- The FDS case warnings link the published FDS case page instead of a
  path in the repository (#323).
- The analysis scripts that call `run.py` report a run that ends with
  exit status 2 as incomplete instead of using it silently (#449).

### Documentation

- Smoke speed model: FDS+Evac reference speeds from the guide's component
  test; the plot is no longer called a verification, and new
  verification tests check the speed and FED cases of the FDS+Evac guide
  against formulas rebuilt from `evac.f90` and `func.f90` (#631).
- Web GUI: the `run.py` listing matches the exported script (#558, #576).
- Terminal UI: the Recent tab (#600).

## [0.3.0] - 2026-10-05

### Added

- `pyfds-evac-tui`, a terminal UI (`pip install 'pyfds-evac[tui]'`, built
  on Textual): pick a scenario and FDS folder, configure with the options
  of `pyfds-evac` (inactive options greyed out with the reason), review
  the effective configuration and the equivalent command, run in a
  separate process with a live plan view of walls, exits, agents and
  smoke, and inspect the outcome and output files. Runs write to the GUI's
  folder layout under `./results`; the same options give the same files as
  `pyfds-evac` (#485). Keys and navigation:
  - every footer shows `^q quit  ? keys  ^k palette`; `?` and `F1` open the
    key list on every step (#598, #583);
  - `ctrl+n` / `ctrl+p` go to the next / previous step, and the footer names
    the target; `Esc` also goes back; the command palette is on `ctrl+k`;
  - on Configure, `↑`/`↓` move between options and the focused option's row
    is highlighted as in the palette; a click on an inactive option shows
    why it is inactive;
  - the FDS folder box and the Open file tab browse folders as Emacs `dired`
    does, with fzf-like filtering, `Tab` completion and `..`; FDS output
    folders and scenarios are marked;
  - on Results, `←`/`→` replay the plan frames, `v` opens it full screen, and
    `Enter` on an output file previews it (text lines, SQLite tables, folder
    contents) with `y` copy path and `o` open (not over SSH);
  - in a terminal with 256 or 16 colours, a notice says the theme colours
    are approximate and how to get truecolor (#599).
- `pyfds_evac.config.frontend`: the run folders and outcome wording the GUI
  and the TUI share (provisional) (#485).
- `pyfds_evac.config`: one model of the run options (name, type, unit,
  default, choices, help, the Python field each sets) from which the
  `pyfds-evac` parser and the GUI form are built, the effective
  configuration of a run (models on or off and why, options with their
  origin, options that have no effect, setup warnings and errors) and the
  equivalent command and Python script. Provisional public API: it can
  change in 0.3.x. Flags, defaults, help and results are unchanged (#484).
- `--show-config` prints the effective configuration and exits without
  running; exit status 1 when the configuration has an error (#484).
- The run manifest written with `--output-sqlite` records the effective
  configuration under `configuration`, checked against the seed, models and
  model parameters the run used (`ScenarioResult.run_settings`,
  provisional) (#484).
- `ProgressEvent` counts incapacitated agents and flow agents not yet
  spawned (`incapacitated`, `not_spawned`; provisional) (#484).
- For the terminal UI (#485), provisional:
  - `pyfds_evac.config.rules.applies` / `applicability`: whether each
    option changes the run, also at its default, with the rule and reason
    of the "has no effect" warnings; `Parameter.tier` (`common` for the
    GUI's sections, else `advanced`).
  - `pyfds_evac.core.run_stream.stream_run`: runs the options as
    `pyfds-evac` does and sends status events instead of printing:
    phases, log lines, warnings (with the simulated time), progress, a
    `PlanEvent` (walkable outline, exits and their openings, signs, spawn
    areas, smoke mode, the FDS slice height read), throttled `FrameEvent`s
    (agent positions and states, agents per exit, a coarse float16
    extinction grid) and a `ResultEvent` with the outcome (evacuated,
    total, remaining, incapacitated, not spawned, end time, seed, files).
    Frames are off unless asked for; results are the same with them.
  - `ScenarioResult.agents_incapacitated`.

### Changed

- An option set away from its default that changes nothing in the run now
  logs a warning at setup, e.g. `--enable-fic-speed has no effect without
  --fds-dir.` Runs with default options log nothing new (#484).
- `uv.lock` takes the security fixes of pillow, starlette, anyio, idna,
  soupsieve and oauthlib (#525).
- `uv run app.py` and `python -m pyfds_evac.webapp.app` listen on
  127.0.0.1 instead of all interfaces, as `pyfds-evac-gui` does; `--host`
  and `--port` work as for `pyfds-evac-gui`. All three print a warning
  when `--host` makes the GUI reachable from other computers. `app.py` and
  `python -m pyfds_evac.webapp.app` now stop with a usage error on
  arguments other than `--host` and `--port` (#477).
- GUI and TUI results show an Incapacitated count after Remaining, or
  "not modelled in this run" when no dose model applies. Counts read
  "e of n agents", or "e of n that entered" when flow agents were cut
  off. The smoke overlay draws the horizontal FDS slice at the run's
  smoke slice height on fixed K bins, with a caption naming the slice
  and the frame time. The smoke chart has fixed axes, a dashed mean K
  and a numeric summary. `ResultEvent` and `PlanEvent` gain
  `incapacitation_modelled` (#321).

### Fixed

- The GUI no longer prints a `SyntaxWarning: invalid escape sequence`
  on its first import: a regular expression in its inline JavaScript was
  not escaped for Python. The page sends the same JavaScript (#476).
- The custom replay speed of the GUI's trajectory viewer shows a decimal
  point on a host with a comma region (`1.5`, not `1,5`). It takes digits
  with a point, at least 0.05; any other value (`1,5`, `2x`, `-1`) is not
  applied, and a message under the controls says so and names the speed
  that is kept. Before, `1,5` applied as 1 (#493).
- The GUI's results-only view lists the run manifest under "Output
  files", as the finished view does (#494).
- GUI and TUI runs write the exit history CSV
  (`<run>_exit_history.csv`, as `--output-exit-history`) to the run's
  folder, and the GUI lists it with the other output files. Before, no
  front end set the option, so the file was never written (#547).
- An unknown routing `cost_model` or smoke `speed_law` raises
  `ValueError` and names the allowed values. Before, any `cost_model`
  other than `"gate"` ran the additive model and any `speed_law` other
  than `"fridolf"` ran lund, so `"Gate"` or `"Fridolf"` silently gave the
  other model. Names are matched exactly (`"gate"`, `"additive"`,
  `"lund"`, `"fridolf"`); an absent key still means `"gate"` and
  `"lund"`. Valid inputs give the same results (#305).
- A scenario JSON accepts `desired_speed`, `desired_speed_distribution`
  and `desired_speed_std` as aliases of `v0`, `v0_distribution` and
  `v0_std`, as `Scenario.set_agent_params()` does. Before, the run
  ignored them without a warning and used 1.25 m/s. A distribution that
  sets an alias and its `v0*` key to different values is an error; equal
  values are accepted. Scenarios without these keys run unchanged. The
  SocialForceModel agent parameters fall back to 1.25 m/s, not 0.8, when
  no `v0` is given; no run reached that fallback (#143).
- In the layer heat regime, the effective configuration reports a
  missing layer input once, not twice, and attributes layer errors to
  the layer emissivity option, not to `heat_emissivity` (#522).
- A `run_scenario` that fails removes its temporary trajectory SQLite
  and its manifest. Before, they were left behind (#331).
- Stale user-facing text: the usage of `scripts/run_and_plot.sh` names a
  finished FDS run as `<fds-dir>`; the `--smoke-slice-height` help names
  walking speed, FED and sign legibility; `examples/walkthrough.py` uses
  the 1.6 m slice height; `examples/rset_ensemble.py` writes its figure
  to a temporary folder or to its first argument, not over the tracked
  site figure (#312).

### Documentation

- New Terminal UI page (#537).
- Scenario JSON and Troubleshooting document the exact names of
  `cost_model` and `speed_law` and the `desired_speed*` aliases; Usage
  tables the defaults of `pyfds-evac` and `run_scenario()` (#584, #585).
- Visibility (Fundamentals): Jin's limits of 0.15 1/m for occupants
  unfamiliar with a building and 0.5 1/m for familiar ones, checked
  against Jin (1981); the routing threshold of 0.5 1/m applies to all
  agents (#515, #608).
- Coming from FDS+Evac names FDS 6.7.7 as the last FDS+Evac release, and
  the Wayfinding, Route-cost gate and model comparison pages mark
  0.03 1/m as the Evac 2.6.0 door threshold (#542, #543).
- Fundamentals pages state published laws only; the slice-height default
  moved from ASET/RSET to the docs (#588).

## [0.2.4] - 2026-10-03

### Added

- `scripts/release_check.sh` has an install gate, in `--quick` and
  `--full`: it builds the wheel of the commit and, per supported Python
  version, installs `<wheel>[gui]` with plain pip into a fresh venv. It
  checks `pip check`, `pyfds-evac --help`, an argument error,
  `python -m pyfds_evac --help`, the GUI page and the `ISO-table21`
  scenario from a folder outside the repository, and the install hint
  of `pyfds-evac-gui` without the extra. The first `pyfds-evac --help`
  and `pyfds-evac-gui --help` after the install are timed with an empty
  matplotlib cache and fail above 1 s. CI runs the same check on Python
  3.12 with a 3 s limit (#478).

### Fixed

- `pyfds-evac --help` and argument errors no longer load numpy. The
  heat options of the parser read their constants from `core.fed`,
  which loaded the FDS slice sampler and numpy with it; the sampler now
  loads when FDS data is read. On macOS the first numpy import after an
  install took up to 1.2 s and made the 1 s limit of the install gate
  fail now and then (#503).

### Documentation

- New how-to "Create a scenario": the three ways to get `config.json` and
  `geometry.wkt` (JuPedSim Web, an example download, matching the FDS
  deck), the keys to add by hand after an export from the app, and how to
  check a scenario before a run (#506, #512). Scenario JSON documents
  `waypoint_routing`, `transitions` and `journeys_v2`.
- `CONTRIBUTING.md` is one screen: issue, fork, pull request. Setup, CI,
  docs build, commit style and versioning moved to a new Development
  page. The Limitations page states the release policy (SemVer) (#511,
  closes #502).

## [0.2.3] - 2026-10-03

### Fixed

- `pyfds-evac --help` and argument errors return at once, also on the
  first call after an install: JuPedSim, fdsreader, fdsvismap and
  matplotlib now load when a run starts, not when the command starts.
  The first run after an install still builds matplotlib's font cache.
  Flags, defaults and outputs are unchanged (#496).

## [0.2.2] - 2026-10-02

### Changed

- `pyfds-evac --help` is shorter to read: a one-line usage
  (`pyfds-evac --scenario PATH [--fds-dir DIR] [options]`), a description
  of what the tool does, the flags in eight groups (scenario and run,
  outputs, FDS input and smoke, toxic gas, heat, routing, visibility and
  signs, ASET/RSET tools) and copy-paste examples. It is rendered by
  rich-argparse, a new runtime dependency (`>=1.8`), in colour on a
  terminal and as plain text when piped or with `NO_COLOR`. Flag names,
  defaults, choices and behaviour are unchanged.

### Fixed

- GUI: decimal fields show "1.6", not "1,6", when the operating system's
  region uses a decimal comma (Chromium on macOS formats number inputs
  by the OS region). They are text fields now; a typed comma is flagged
  before the run starts. Submitted values are unchanged (#487).
- GUI: "Artifacts written" and the results-only file list show the
  results folder once, with a Copy path button, and each file relative
  to it; the full path is in the tooltip (#488).
- GUI: the Smoke and Cognitive map growth plots are left out when the
  run has no data for them (no smoke source, no agent's cognitive map
  grew); one "Not shown" note says why (#489).
- A default run no longer prints the `Reroute debug` trace of the
  rerouting pass; it is a debug log, printed with the `--debug` flag. The
  command line prints fdsreader's repeated module-parse warning (such as
  `Module vents`) once instead of once per opened case. Results and
  written outputs are unchanged (#486).

## [0.2.1] - 2026-10-02

First release on PyPI: `pip install pyfds-evac`.

### Added

- Releases are published to PyPI as `pyfds-evac` by a GitHub workflow
  with Trusted Publishing, when a GitHub release is published (#472).
  The sdist leaves out the site, specs and working material.

### Changed

- fdsvismap 0.3.2 replaces 0.3.1, still pinned exactly. Its code is the
  same; it allows scikit-image `>=0.23.2,<1.0` instead of `~=0.23.2`.
  The uv override of scikit-image is removed, and `pip install` now
  works on Python 3.12, 3.13 and 3.14. The lock moves scikit-image from
  0.23.2 to 0.26.0 on Python 3.12, as on 3.13 and 3.14 already; a seeded
  reference run gives identical trajectories and visibility maps (#479).

### Fixed

- The CLI and the GUI work from an installed wheel (#471). The CLI moved
  from `run.py` into `pyfds_evac.cli` and installs as the `pyfds-evac`
  command and as `python -m pyfds_evac`; `run.py` still runs it, with the
  same flags, defaults and outputs. The GUI starts with the
  `pyfds-evac-gui` command (gui extra; without it the command says how to
  install it), listening on 127.0.0.1:5001; `uv run app.py` still works.
  Installed outside a source checkout, the GUI reads scenarios from
  `./assets` and writes `uploads/` and `results/` under the directory it
  starts in, not under site-packages.

### Documentation

- Install, Web GUI, Usage, Quickstart, Troubleshooting and the README
  describe `pip install pyfds-evac` and the installed commands
  `pyfds-evac`, `python -m pyfds_evac` and `pyfds-evac-gui`: where the
  GUI reads and writes, its 127.0.0.1 default, the message without the
  gui extra, and that an example zip unpacks into a folder of its own
  (#475). The README links are absolute, so they work on PyPI.
- The page "A crowd in a real fire" is renamed "A crowd in a fire". Its
  address (`first-fds-case`) and anchors stay, so links keep working.
  The Fundamentals and the figure of the design-fire page say "fire"
  where they said "real fire".

## [0.2.0] - 2026-10-02

Highlights. Smoke along a route now changes an agent's exit: route costs
add smoke and dose, and a gate on the route's optical depth rejects a
smoky path. Agents choose exits from a cognitive map that grows with
familiarity, signs they can read and exits they discover. The heat dose
follows ISO 13571 and the SFPE Handbook, with opt-in total-flux,
hot-layer and `INTEGRATED INTENSITY` methods. Defaults follow FDS+Evac
where a mechanism has a direct counterpart. Exits can open and close on
a schedule. A run checks its scenario against the FDS domain and stops at
the end of the FDS output. A run that reaches its time limit with agents
inside is reported as incomplete, and `run.py` then exits with status 2.
Seeded results differ from v0.1; see Changed. pyFDS-Evac runs on Python
3.12, 3.13 and 3.14. Release 0.2.0 is installed from the source tree
with uv; it is not published on PyPI.

Breaking changes, which make this a MINOR release while MAJOR is 0:

- Python 3.12, 3.13 or 3.14 is required; Python 3.11 and earlier are no
  longer supported (Removed).
- Exit status and run outcome: `run.py` exits with status 2 for an
  incomplete run, and `success` is then `False` (Changed).
- A run that outlasts the FDS output stops with `FdsHorizonError` (Changed).
- Defaults follow FDS+Evac: sampling height, FIC slowdown, heat dose,
  incapacitation, O2 threshold, pre-movement and `v0` (Changed, Migration).
- Heat: the ISO 13571 clothed law by default, and one threshold for gas and
  heat (Changed).
- Seeded placements and outcomes differ from earlier versions (Changed).
- Agents leave at an exit when their centre enters the exit polygon, and the
  opening exit is ranked from each agent's position (Changed).
- Exits are priced from where the agent stands, which changes route
  switches and exit choice in smoke (Fixed, #451).
- Rerouting is on by default, `w_queue` defaults to 0, `EXTINCTION` is no
  longer read as smoke, and the FDS decks and demo assets moved to
  `fds_directory/` and `assets/t_junction/` (Changed).
- `speed_law="fridolf"` is Eq. 7 of Fridolf et al.; the V/(V+2) law is
  removed (Changed).
- New output columns and manifest keys: `in_fds_domain`, `fds_coverage`,
  `outcome`, `agent_seeding` and the heat columns (Added, Changed).
- Web GUI: the cumulative FED chart, sparkline and mean line (Removed).
- The unused modules `pyfds_evac.config` and `pyfds_evac.utilities`
  (Removed).

### Added

- `scripts/release_check.sh`, the release gate. In a detached worktree of
  the current commit it runs the tests per supported Python, builds and
  follows the download bundles, runs the documented commands listed in
  `scripts/release_check.toml` and builds the site, then writes
  `release-check-<commit>.md`. Checks of pages an open issue already
  lists are reported as STALE and do not fail the gate (#462).
- Python 3.13 and 3.14 support; CI tests 3.12, 3.13 and 3.14.
  On 3.13 and 3.14, `uv sync` installs scikit-image 0.26 instead of the
  0.23 that fdsvismap requires, which does not build there; fdsvismap's
  sight lines are unchanged. A pip install needs Python 3.12.
- A setup check of the scenario against the FDS slice coverage: the
  walkable area, exits, checkpoints, spawn areas and route edges outside
  the slices of every sampled quantity (m² and m), and signs outside them
  or off the vismap grid, are logged once and recorded as `fds_coverage` in
  the run manifest and in `metrics`. The smoke and FED histories gain an
  `in_fds_domain` column, `agent_scalars` the same column, and the run ends
  with a count of agents and samples outside (`metrics["fds_outside"]`).
  Outside the slices the values are unchanged: ambient air and clear sight,
  as in FDS+Evac.
- `--require-fds-coverage` (`require_fds_coverage=True` on
  `run_scenario`, `ExtinctionField`, `FdsFedField`, `FdsHeatField` and
  `VisibilityModel`): anything the setup check finds outside is an error,
  and so is any smoke, FED, heat or sign-visibility sample outside the
  slices (`FdsDomainError`, naming the quantity, position and time).
- Exits that open and close on a schedule: the optional exit keys
  `open_from_s` and `closed_after_s` keep an exit open while
  `open_from_s` ≤ t < `closed_after_s`. A closed exit removes nobody, is left
  out of route ranking and of explore and wander targets, and an agent
  heading for it re-evaluates at the next reroute check, on the exits it
  knows; the switch is logged as `exit_closed`. An agent that knows no other
  node waits at the closed exit. An opened exit is taken at the next regular
  re-evaluation. A schedule needs rerouting and routed agents:
  `--no-enable-rerouting`, `--smoke-blind`, `--replay-exits` and agents on
  JuPedSim journeys are rejected. `StageNode` gains `open_from_s`,
  `closed_after_s` and `is_open()`; `route_graph` gains
  `without_closed_stages` and `stage_closed`. Without a schedule results are
  unchanged ([#373](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/373)).
- `assets/station_fahy/validate.py` prints the agreement statistics of the
  Station validation study: T1 over the placed rows (Fahy 117/229 =
  51.1 %) with its signed bias; W, the door-user-weighted total variation
  distance, with the rows under 10 door users pooled; W's noise floor from
  20,000 multinomial resamples of Fahy; the per-run spread over several
  runs; the split at `--t-jam`, descriptive only; and, with `--against`,
  the paired W difference per seed on the agents that exited in both arms.
  A scored row without a model door user counts as distance 1. Agents still
  on the grid at the horizon (`max_simulation_time` of `--config`, or
  `--horizon`) are censored: counted, and left out of T1, W and the
  same-agent set; `observed_matrix` is unchanged
  ([#374](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/374),
  [#382](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/382)).
- `--smoke-blind`, `--replay-exits CSV` and `--output-exit-history CSV`
  for ASET/RSET arms on the same FDS output. `--smoke-blind` samples the fire
  for the smoke and FED histories only: agents walk at free speed, choose
  their first exit with K = 0 and no FED, see signs as without the fire, and
  rerouting and tenability are off; FED, heat FED and FIC still accumulate.
  `--output-exit-history` writes each agent's exit
  (`agent_id,origin,spawn_index,exit_id`), and `--replay-exits` sends the
  n-th agent spawned from an origin in a later run to the exit of the n-th
  agent from that origin there, by clear-air costs on the agent's map,
  failing on a missing spawn, an unknown exit or an exit it cannot apply.
  `run_scenario` takes `smoke_blind` and `replay_exits`, `ScenarioResult`
  gains `exit_history`, and the manifest records both options when on,
  the replay as its agent count and sha256
  ([#341](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/341)).
- `--heat-regime {smoke,layer}` (opt-in, with `--heat-fed-method
  total-flux`; default `smoke`, the behaviour below): `layer` takes the head
  to be in clear air below a hot layer, with q = h(T_g − T_s)/1000 plus the
  net layer flux φ ε_L σ(T_L⁴ − T_s⁴)/1000 and no radiant term of the gas at
  the head, so the two radiant terms are never summed (spec 016). T_L is read
  from a second `TEMPERATURE` slice at `--heat-layer-height`;
  `--heat-view-factor` and `--heat-layer-emissivity` set φ and ε_L. None of
  the three has a default. The FED history gains `heat_layer_temperature_c`
  and the manifest's `heat_flux_parameters` the regime and layer parameters
  ([#222](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/222)).
- `--heat-radiant-source integrated-intensity` with `--heat-u-factor f`
  (opt-in, with `--heat-fed-method total-flux`; default source `gas`): the
  radiant term is the excess f·(U − 4σT_s⁴) over an isotropic field at the
  skin temperature (maintainer decision) from the FDS `INTEGRATED
  INTENSITY` slice at the slice height, in place of the gas term
  ε σ (T_g⁴ − T_s⁴), so q = f·(U − 4σT_s⁴/1000) + h (T_g − T_s)/1000.
  f in [0.25, 1] has no default and is
  required; a case without the slice, a U slice at another height than the
  TEMPERATURE slice, or an agent inside only one of the two slices is an
  error. With `--heat-regime layer` as well, U supplies the radiant term
  and the layer term is not added (U already holds the layer's emission),
  with one warning and `layer_term: false` in the manifest. The FED
  history gains
  `heat_integrated_intensity_kw_m2` and the manifest `radiant_source`,
  `u_factor` and `radiant_flux` (`excess`). Agents outside the FDS domain
  get a zero rate, with U and q NaN in the FED history, and one warning
  per run. Surroundings at or below the skin temperature give no dose for
  any f; a negative excess counts as zero and the rate is never negative
  ([#221](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/221)).
- `--heat-fed-method total-flux` (opt-in, with `--enable-heat-fed`; default
  `convective`): the heat dose is q^1.33/D (SFPE Handbook Ch. 63 Eq. 63.43)
  with q the heat flux to the skin of Eq. 63.49, both terms divided by 1000
  together. The radiant term of q (the gas term, the `INTEGRATED
  INTENSITY` excess or the layer term) counts as zero in the dose below
  2.5 kW/m² (ISO 13571:2012 §8.2, §8.4, spec 016; 2.5 itself counts); the
  convective term counts at every level, so hot air still gives a dose.
  D is the dose of `--heat-endpoint`, the fatal 16.7 without it (SFPE Ch. 63 p. 2384). `--heat-emissivity` (0.5),
  `--heat-convective-coefficient` (5) and `--heat-skin-temperature` (35 °C)
  set the flux; their defaults are assumptions. The FED history gains
  `heat_flux_kw_m2` (the physical q) and the manifest `heat_fed_method`
  and `heat_flux_parameters`, with `radiant_threshold_kw_m2`. This is the
  head-in-smoke regime
  ([#223](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/223)).
- `--heat-endpoint {tolerance,injury,fatal}` (opt-in, with
  `--enable-heat-fed`): the heat dose uses the convective law of that
  endpoint, SFPE Handbook Ch. 63 Eq. 63.45, 63.46 or 63.47, paired with its
  radiant dose (1.33, 10, 16.7; SFPE Ch. 63 pp. 2382 and 2384). The FED history gains `heat_endpoint`,
  `heat_outside_validity` (above 205 °C, an assumed limit, or a non-finite
  temperature) and `heat_humidity` (`unknown`, as humidity is not sampled),
  and the run manifest records `heat_endpoint` and `heat_validity`. Without the option the dose is
  the ISO 13571:2012 law of `--heat-clothing`
  ([#220](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/220)).
- A run warns once when CO is sampled with zero CO2: the hyperventilation
  factor is then 1, and the FDS deck probably has no ambient CO2.
- Web GUI: a light/dark theme switch, a Cancel control for a running scenario,
  a Clear control for finished results, and a trajectory viewer that fills
  the screen in fullscreen. A cancel stops the run at its next progress tick
  or between phases; output files written before the cancel stay on disk.
- `assets/Haspel`: the BUW Campus Haspel ground floor with an FDS deck, for
  a model-to-model comparison with a PathFinder student study. Not yet a
  valid comparison; see `assets/Haspel/README.md`
  ([#134](https://github.com/PedestrianDynamics/pyFDS-Evac/pull/134)).
- `assets/heat_radiometer`: three FDS decks for the heat dose (spec 016,
  L3): a sealed adiabatic room with a hot sooty layer above 2 m, the same
  room uniformly hot (the isotropic control), and a propane burner in the
  open. Skin radiometers and gauges (35 C, h = 8 W/(m2 K)) at 1.6 and
  1.8 m face up, sideways and down next to `INTEGRATED INTENSITY`
  devices and slices. `scripts/verification/heat_radiometer.py` tabulates
  q/U and `heat_radiometer_figures.py` draws it; page
  `docs/testing-heat-radiometer.md`. Reference data for #221-#223; the
  heat model is unchanged ([#224](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/224)).

- Routing and wayfinding since v0.1: congestion-aware routing (#16);
  visibility-aware routing with cognitive maps (#17); auto-routing for
  minimal configs with distributions and exits only (#18), whose
  auto-wired adjacency has physical lengths (#58); familiarity-aware
  frontier exploration for discovery agents (#39); familiarity as a
  probability, with entrance seeding (#59); smoke as a gate on route
  optical depth (#123); cognitive-map growth recorded by `run_scenario`
  (#93).
- An FDS deck generated from a JuPedSim walkable WKT (#28), and placeable
  fires for discovery decks (#117).
- Warnings on silent slice-height and FED mismatches (#67).
- jupedsim 1.4.2 with `WarpDriverModel` (#85).
- Web GUI: FDS smoke overlay in the trajectory viewer (#36), playback
  speed and a live FED panel (#37), a dark theme (#38), results-only runs
  and scenario upload (#109), a theme switch, run controls and a working
  fullscreen viewer (#130), and a "Show equivalent Python" export (#329).
- Verification and test scenarios: ISO 20414 Tables 21 and 22 (#82, #83),
  stationary FED against FDS output (#74), blind-spawn discovery (#66),
  cognitive-map acquisition and exit visibility scenarios (#50, #54), and
  an in-repo world generator with invariant tests on generated decks
  (#97).
- CI runs the whole test suite (#381) and reports coverage on Codecov
  (#435). Golden snapshots pin rerouting decisions (#201), and tests pin
  route smoke sampling, scenario loading, spawn placement and direct
  steering (#438-#441).
- The FDS+Evac source of FDS 6.7.6 is bundled with an `evac.f90` notice
  as the reference for the ported equations (#205, #206), and the
  repository has community health files (#203).

### Changed

- fdsvismap 0.3.1 from PyPI replaces the git pin, pinned exactly because
  `visibility.py` patches its private `_get_visibility_array`. numpy is now
  at least 2.1. fdsvismap 0.3.1 also picks the horizontal slice nearest the
  height (fdsvismap#55), so the patch of fdsreader's slice lookup is
  removed; the extinction slice is still chosen by
  `fds_sampling.select_horizontal_slice` and passed by index. Vismap caches
  written before are rebuilt (cache format 5). `pyfds_evac/jpstooling.py`,
  `scripts/demo_vismap_phase0.py` and `scripts/demo_cognitive_map_vis.py`,
  which used the removed waypoint API and had no caller, are deleted.
- A run that reaches `max_simulation_time` with agents inside, or with flow
  agents still to enter, is incomplete: `success` is `False` (it was
  `True`, #139), the new `metrics["status"]` is `"incomplete"` (else
  `"completed"`), and `metrics["agents_not_spawned"]` counts the flow agents
  that never entered. The run manifest records the same under `outcome`,
  and the `run.py` summary line reads `Simulation incomplete: time limit
  reached after …`. `run.py` exits with status 2 for an incomplete run
  (outputs are still written); `scripts/run_and_plot.sh`,
  `scripts/sweep_queue_weight.py` and `assets/schroeder2015_route/run_p1.sh`
  accept it.

- **Seeded placements differ from earlier versions.** The start positions,
  their shuffle, the radius and v0 samples and the default pre-movement
  stream of each distribution are seeded from a blake2b hash of the run
  seed, the purpose and the distribution key, not from `seed + index`,
  `seed + 1000` or the bare seed. Distribution 1 under seed s used to draw
  what distribution 0 draws under seed s + 1, so ensembles over
  consecutive seeds reused streams; in the full-config initialiser all
  t=0 distributions shared one position stream and one pre-movement
  stream. An explicit `premovement_seed` still wins. The manifest's
  `agent_seeding` is now `spawn-key-blake2b-v2`; per-agent seeds are
  unchanged. Goldens and the cheap documented numbers were regenerated
  ([#360](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/360)).
- **An agent leaves at an exit when its centre enters the exit polygon**,
  not within its radius + 0.5 m of a target point inside it, so the door
  width sets the door flow. Before, a door drawn flush with a wall acted
  up to about 1.3 m wider and agents left from the room beside it.
  Checkpoints keep the distance rule. A single agent now leaves about
  0.3 s later; crowd results move by more, since the door now bounds the
  flow (the golden decks end up to 0.8 s later). The golden snapshots,
  the single-run pages, the RSET how-to and ISO Test 18 are regenerated;
  the with/without-fire how-to
  ([#391](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/391)),
  the Schröder study
  ([#388](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/388)),
  the web GUI screenshots
  ([#389](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/389))
  and the pages still on runs before #360 (A crowd in a real fire,
  familiarity, wayfinding;
  [#384](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/384))
  still show the earlier runs
  ([#349](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/349)).
- **The opening exit is ranked from each agent's position**, as
  re-evaluation ranks it, not from its spawn area's node. Before, every
  agent of one spawn area started towards the same exit, including agents
  beside another door; a shortest-path crowd in a room with two doors now
  splits between them. The golden snapshots and the example outputs are
  unchanged
  ([#350](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/350)).
- **Seeded outcomes differ from earlier versions.** Every per-agent random
  draw is seeded from the run seed and the agent's spawn key
  `(origin, spawn_index)`, through a blake2b hash that does not depend on
  the process, the platform or `PYTHONHASHSEED`, not from the JuPedSim id,
  a per-distribution index or a stream shared by all agents: the
  familiarity map, the start stage and target points, the journey variant
  of a flow spawn (now one draw per spawn, not per candidate position),
  the later direct-steering target, wait and next-stage draws (each on its
  own stream), the probabilistic gas and heat incapacitation thresholds
  and the reevaluation offset, `((spawn_index + 1) % steps) * dt`. The
  same scenario and seed therefore give other trajectories and counts than
  before; goldens and documented numbers were regenerated. A second run in
  the same process now gives the same results as a fresh one, under other
  JuPedSim ids, and a refused spawn no longer shifts the draws of later
  agents. The JuPedSim id stays the key of all per-agent state and output.
  Exit histories written before this change replay without error but pair
  agents whose draws differ; the manifest gains `agent_seeding`
  (`spawn-key-blake2b-v1`) to tell the two apart. A flow journey variant
  with a positive weight and no valid entry stage now fails at setup
  ([#353](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/353),
  [#198](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/198)).

- **Breaking:** a run that outlasts the FDS output stops instead of
  holding the last slice frame. `build_run_kwargs` (so `run.py` and the
  web GUI) rejects a `max_simulation_time` more than one slice output
  interval past the last frame of any FDS slice at setup, even when all
  agents would leave before `T_END` (the default of 300 s now fails on a
  shorter FDS run), and smoke, gas FED, heat FED and sign-visibility
  samples past that point raise `FdsHorizonError`, a `ValueError`, naming
  the quantity, the requested time and the last FDS time. Previously every
  such sample silently returned the last frame, so agents walked through
  frozen smoke and kept accumulating dose at the final concentrations.
  `--allow-fds-horizon-hold` (and `allow_horizon_hold=True` on
  `SliceFieldSampler`, `load_slice_sampler`, the `from_fds` constructors
  and `VisibilityModel`) restores the hold with one warning per quantity
  and a setup warning ([#340](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/340)).
- With `--enable-heat-fed` the default convective law is ISO 13571:2012
  Eq. (9), fully clothed,
  t = 4.1e8 · T^-3.61 min (T in °C, air with less than 10 % water vapour),
  in place of SFPE Handbook Eq. 63.44, t = 5e7 · T^-3.4 min. At 100, 150
  and 200 °C the time to heat FED = 1 grows from 7.9, 2.0 and 0.75 min to
  24.7, 5.7 and 2.0 min. `--heat-clothing unclothed`
  (`opts.heat_clothing`, `DefaultHeatFedModel(..., clothing="unclothed")`)
  selects ISO Eq. (10), which has the constants of Eq. 63.44, and gives the
  previous behaviour. The manifest records `heat_clothing`.
  `--heat-endpoint` and `--heat-fed-method total-flux` are unchanged
  ([#290](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/290)).
- The heat threshold is now the gas threshold `--fed-threshold`, as ISO
  13571:2012 asks for one threshold for FED and FEC (§5.4, §8.5). `--heat-fed-threshold` and
  `TenabilityConfig.heat_fed_threshold` default to none; a value sets a
  separate heat threshold, logs a warning that it departs from ISO, and is
  recorded in the manifest as `heat_fed_threshold_override`. Runs with the
  default `--fed-threshold 1.0` are unaffected; a run that changed
  `--fed-threshold` and wants the previous heat threshold passes
  `--heat-fed-threshold 1.0`. Both doses stay deterministic by default.
- Docs: Models › Heat explains where the 2.5 kW/m² radiant threshold of
  total flux acts: from about 285 °C at the default ε, with a step in the
  rate there and no radiant dose at the 200 °C anchor. A figure
  (`scripts/figures/heat_radiant_threshold.py`) shows it, and the
  verification table lists the total-flux, layer, `INTEGRATED INTENSITY`
  and threshold tests.
- Docs: Fundamentals › Incapacitation thresholds states what is known
  about the population spread of heat tolerance: SFPE Ch. 63 gives figures
  only for radiant lethality, which imply σ ≈ 0.22 if log-normal, not the
  borrowed 0.94. No code change; the heat threshold stays deterministic by
  default ([#225](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/225)).
- Heat FED tests take their expected values from the SFPE Handbook
  (5th ed., Ch. 63) instead of the code's own formula: Eq. 63.44 as printed
  (p. 2382), Table 63.20's convective rows (p. 2383) and Table 63.17's
  dry-air rows (p. 2375). Table 63.21 (p. 2385, whose values follow
  Eq. 63.45 despite its caption), Table 63.20's radiant rows and a
  walking-past-a-flame case are added as reference values for a future
  Eq. 63.45 option and the planned radiant term; they call no pyFDS-Evac
  code. The heat dose
  itself is unchanged
  ([#219](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/219)).
- Docs, heat dose: each formula states whether it takes incident flux, net
  flux or air temperature; Models › Heat and Limitations say that heat
  FED = 1 and gas FED = 1 are different endpoints that set the same
  `incapacitated` flag, told apart only by `incapacitation_cause`; the
  stale line references on Models › FED are corrected, the `fed.py` ones
  checked by a test
  ([#218](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/218)).
- Performance: the per-step speed update of direct-steering runs scans
  only the zones whose speed factor is not 1, precomputed once per run
  (`active_steering_zones`), and leaves an agent outside every such zone
  alone while its speed state (base speed, smoke, FIC, active zone) is
  unchanged. Trajectories are identical. Any code that writes an agent's
  `desired_speed` must also update its speed state (#240).
- Web GUI: a flag with a fixed set of choices (the heat clothing, endpoint,
  dose method, radiant source, regime and heat incapacitation mode) is a
  dropdown of its argparse choices with the CLI default preselected, in
  place of a free text field. A flag without a default offers a blank
  "default" entry.
- Web GUI: the FED section is titled "Purser / FDS" instead of
  "ISO 13571"; the coded form is the Purser sum as in the FDS `FED` function.
- `speed_law="fridolf"` now implements Eq. 7 (method 3) of
  Fridolf, Ronchi, Nilsson & Frantzich (2019),
  [doi:10.1016/j.tust.2019.04.016](https://doi.org/10.1016/j.tust.2019.04.016),
  also in Fridolf et al. (2018, SFPE extended abstract), a summary of their
  2016 SP report:
  w = min(v₀, max(0.2, v₀ − 0.34 (3 − V))) with V = C/K. C = 3 is the
  coded FDS default; the 2019 paper used A = 2 for reflecting targets. The
  reduction is additive with an absolute 0.2 m/s floor, and speed is
  unchanged above 3 m. The option used to compute V/(V+2), which has no
  known source; that law is removed and cannot be selected. New
  `SmokeSpeedConfig` fields: `fridolf_slope`, `fridolf_visibility_threshold_m`,
  `fridolf_min_speed_m_per_s`. `SmokeSpeedModel.sample` and `speed_factor`
  take an optional `free_speed_m_per_s` (1 m/s, method 1, if omitted)
  ([#146](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/146)).

Defaults now follow FDS+Evac where a mechanism has a direct FDS+Evac
counterpart ([#157](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/157)).
See [Defaults follow FDS+Evac](https://pedestriandynamics.org/pyFDS-Evac/docs/getting-started/coming-from-fds-evac/#defaults-follow-fdsevac).

- Smoke, heat and visibility are sampled at 1.6 m (`HUMAN_SMOKE_HEIGHT`)
  instead of 2.0 m.
- The irritant (FIC) slowdown is off by default. `--enable-fic-speed` turns it
  on.
- The HCN term of the FED subtracts NO + NO2 and uses the offset 1/220, as the
  FDS `FED` function that FDS+Evac calls, instead of NO2 alone with 0.0045
  (FDS+Evac Guide Eq. 15)
  ([#159](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/159)).
- The CO2 hyperventilation factor is 1 when there is no CO2 (or no CO2
  reading), as in the FDS `FED` function, instead of exp(2.0004)/7.1 = 1.0411.
  FED from CO, HCN, NOx and irritants in CO2-free air is therefore about 4 %
  lower; this matches FDS's `FED_FIC` verification case. Runs with FDS's
  default ambient CO2 (about 0.04 vol %) are unaffected; only cells with
  exactly zero CO2 change
  ([#194](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/194)).
- The O2 term of the FED applies below 20 % O2 instead of 19.5 %.
  `--o2-threshold-percent` sets the threshold.
- A spawn area that sets no pre-movement gets a constant 10 s (`PRE_MEAN`),
  with a warning, instead of 0 s. A `constant` pre-movement distribution is
  added.
- A spawn area that sets no `v0` walks at 1.25 m/s (`VEL_MEAN`) instead of
  1.2 m/s.
- The convective heat dose is off by default. `--enable-heat-fed` turns it on;
  before, it was on whenever the FDS output had a `TEMPERATURE` slice.
- Heat incapacitation is deterministic by default: every agent stops at the
  heat threshold, which is `--fed-threshold` unless `--heat-fed-threshold`
  overrides it. No population spread for heat is published; the
  log-normal draw with σ = 0.94, borrowed from the gas dose, is opt-in with
  `--heat-incapacitation-mode probabilistic`.
- Gas incapacitation is deterministic by default: every agent stops at
  `--fed-threshold` (1.0), as in FDS+Evac. The per-agent log-normal draw
  (σ = 0.94, fitted to NIST TN 1797) is opt-in with
  `--incapacitation-mode probabilistic`. The web GUI's default output folder
  is `results/<scenario>/deterministic/…` accordingly
  ([#235](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/235)).

- Rerouting is on by default and re-evaluates every 1 s (#41).
- `w_queue` defaults to 0; the Station case sets its calibration against
  Fahy Table 2 (0.03) in its deck (#90, #94).
- Clear-air visibility comes from fdsvismap (#95), and the cognitive map
  is the only visibility gate (#53). Discovery decks without FDS data use
  clear-air sight instead of unlimited sight (#117).
- `EXTINCTION` is no longer read as the smoke extinction coefficient; a
  deck needs a `SOOT EXTINCTION COEFFICIENT` slice (#71).
- Repository layout: `fds_data/` and `testing directory/` are merged into
  `fds_directory/` (#47), and `assets/demo` is `assets/t_junction`; unused
  scenarios are retired (#51).

**Migration.** To reproduce results from earlier pyFDS-Evac versions, pass
`--smoke-slice-height 2.0 --enable-fic-speed --o2-threshold-percent 19.5
--enable-heat-fed --heat-incapacitation-mode probabilistic
--incapacitation-mode probabilistic` to `run.py` (or set the matching `opts` attributes), and
give every spawn area `"use_premovement": false` and `"v0": 1.2` unless it
already sets them. Python callers that build the models themselves pass
`TenabilityConfig(enable_fic_speed=True, heat_incapacitation_mode="probabilistic",
incapacitation_mode="probabilistic")`,
`DefaultFedConfig(o2_threshold_percent=19.5, slice_height_m=2.0)`, and
`slice_height_m=2.0` to `SmokeSpeedConfig`, `ExtinctionField.from_fds`,
`FdsHeatField.from_fds` and `VisibilityModel`; a heat dose needs a
`DefaultHeatFedModel` passed to `run_scenario`, as before. The earlier HCN form is not available: it was a
documentation error in the FDS+Evac Guide, and it differs from the current
one only when NO is present or by the offset, 4.5 × 10⁻⁵ /min.

### Removed

- Python 3.11 support. pyFDS-Evac requires Python 3.12, 3.13 or 3.14
  (`requires-python = ">=3.12,<3.15"`). Python 3.15 waits on jupedsim
  wheels for it.
- The unused modules `pyfds_evac.config` (`SimulationConfig`) and
  `pyfds_evac.utilities` (`distance`); nothing in the package has
  imported them since `jpstooling.py` was removed. Code that imports
  them breaks; this is acceptable for 0.2.0 under SemVer 0.x. Also the
  three images in `assets/t_junction/` written by the removed demo
  scripts (`cognitive_map_evolution.png`, `vismap_aset.png`,
  `vismap_coverage.png`).
- Web GUI: the Cumulative FED results chart, the FED sparkline and the mean
  FED line. The viewer and the live chart show the highest FED of any agent
  at each time.

- The notebooks and `Gregory.md` (#205).

### Fixed

- A directional sign is legible from its own grid cell. fdsvismap before
  0.3.0 divided 0 by 0 there, so the sign was hidden and
  `visibility_to_node` returned `None`. Only FDS-backed discovery runs whose
  agents pass a sign's cell change; on the first FDS case 70 of 150 agents
  leave instead of 72.
- Exits are priced from where the agent stands (#451). The path search
  starts at the agent's position and never routes back through the node the
  agent last left, the first leg is charged the smoke on the
  walk ahead of the agent rather than a share of its edge's mean, and the
  current exit is never priced above the path the agent walks
  (`rank_routes(current_path=...)`, #186). An agent past smoke near its
  origin no longer leaves an exit a few seconds ahead for a detour, and a
  walk back through smoke is charged. Without `agent_position` nothing
  changes; FED keeps the share of the first segment (#171).
- The mean extinction of a route edge (`k_avg`) averaged over all samples
  of its polyline, so short segments and interior vertices weighed too much
  and the mean depended on where the routing engine put its vertices. It is
  now the length-weighted mean of the per-segment means; the sample points
  and the worst sample `k_max` are unchanged, and so are two-point edges
  and clear-air runs. Route costs and choices in smoke change (#437).
- In a deck with journeys, agents of a distribution without a journey whose
  nearest exit is throttled stood at their spawn points until the time
  limit. They are now steered to that exit and leave through it under its
  cap (#434).

- A point that some loaded gas slices cover and others do not raises
  `ValueError`, as heat already did, instead of reading ambient air for
  every gas ([#427](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/427)).
- An agent off the vismap grid no longer reads the sign visibility of the
  nearest edge cell. It sees a sign in clear air when the sign is within its
  reading distance, measured from the agent, and `visibility_to_node`
  returns `None` there. A sign off the grid logs a warning, as fdsvismap
  casts its sight lines from the grid edge
  ([#426](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/426)).
- An agent could stop 0.01-0.02 m short of an exit polygon drawn thinner
  than about 0.25 m against a wall, held there by the wall or a door jamb,
  and was never removed; about one run in ten of the Schröder room configs
  ran to `max_simulation_time` with one or two agents left. An exit now
  also counts as reached when the agent's centre is within 0.03 m of its
  polygon. A single agent leaves about 0.02 s earlier (clear ISO corridor
  79.26 -> 79.24 s); the golden decks end 0.02-0.10 s earlier. The golden
  snapshots, the single-run pages, the RSET how-to and ISO Test 18 are
  regenerated; pages already on earlier runs keep their notes
  ([#401](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/401)).
- A flow spawn whose setup failed after `add_agent` had succeeded was
  retried at the next candidate position, which left a half-initialised
  agent in the simulation and added a second one. The error is now raised
  ([#353](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/353)).

- Sign legibility and the route `next_node_not_visible` gate read the
  horizontal extinction slice nearest `--smoke-slice-height`, the slice
  walking speed and FED read, with the same warning when it is more than
  0.5 m away. fdsvismap used fdsreader's `get_nearest`, which returns the
  first horizontal slice declared, or a vertical one through the plan
  origin. Visibility caches are rebuilt (format 4)
  ([#296](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/296)).

- `scripts/fed_heat_hand_calc.py` cited "ISO TS 13571 eq. 5" for
  t = 5e7 · T^-3.4; it is ISO 13571:2012 Eq. (10) (§8.3.2), equal to SFPE
  Eq. 63.44
  ([#291](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/291)).

- A heat-only FDS case (TEMPERATURE slice, no SOOT EXTINCTION COEFFICIENT
  slice) no longer crashes `run.py`. Smoke speed reduction is then off and
  the visibility model falls back to clear air, each with a warning, so
  `--constant-extinction 0 --no-visibility` is no longer needed
  ([#248](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/248)).

- The uniform heat rooms `assets/fed_incap_heat_{100,150,200}c` set `TMPA`
  to the deck temperature instead of 20 °C. FDS started the walls and the
  radiation field at `TMPA`, so the room lost heat at t = 0 and settled
  0.7–1.8 % below its `&INIT` value. It now holds the deck value to within
  1 mK, and the deterministic heat stops of the verification page are the
  closed form at the deck temperature (476 / 120 / 46 s, were 487 / 125 /
  48 s). FDS's device output is committed so CI checks the hold
  ([#253](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/253)).
- With direct steering, an agent slowed by smoke outside every speed zone
  kept its reduced speed once the smoke factor returned to exactly 1 (for
  example on walking into air with K = 0). The restore now also writes when
  the factors last applied were below 1, so the agent walks at its free speed
  again. Runs where agents leave smoke for clear air change; the rerouting
  golden snapshots are regenerated
  ([#246](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/246)).
- The gas FED read the first CO, CO2 and O2 slice listed in the FDS deck,
  whatever its height, instead of the slice nearest `--smoke-slice-height`
  (1.6 m). It now selects each species like smoke speed and heat do. Slice
  selection also skips vertical (PBX/PBY) slices, whose mid-height could
  look closest to the requested height; a quantity with only vertical slices
  now raises an error
  ([#238](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/238)).
- The FDS slice sampler reads the value nearest to the query point: the
  nearest node of a node-centred slice (the FDS default) and the nearest
  cell centre of a `CELL_CENTERED=T` slice, including on stretched grids.
  It used to space the values evenly with half-cell offsets, which on
  node-centred slices read the wrong node for about a quarter of positions
  ([#212](https://github.com/PedestrianDynamics/pyFDS-Evac/issues/212)).
- The O2 hypoxia rate was 60 times too slow (#35, #52), and the FIC speed
  factor compounded every step (#73).
- Routing: first-segment FED and smoke were charged twice mid-leg (#44);
  each agent is routed from its own spawn area (#46) and no-journey agents
  are rooted at their spawn area (#64); distances are measured along the
  walkable area (#48); every route is priced from the agent's position
  (#65) and the frontier is chosen from where the agent stands (#70); the
  first exit comes from the agent's cognitive map, not geometry (#87);
  arrival learning is gated by visibility and learns reverse edges (#96);
  stale `path_choices` no longer trap discovery agents (#107); a stage's
  node lies inside its polygon, at its most open interior point for a
  concave stage (#105, #108).
- Web GUI: trajectories play at the recorded rate (#106), and agents are
  drawn at map scale (#111).
- Assets: the ISO-table21 deck runs (#79), and the Station doorways open
  to their clear width (#110, #112).
- Docs for the release (#470): the ISO Test 19 page runs
  `build_geometry.py` with `uv run python` (#464); bundle READMEs quote
  the printed rows verbatim (#465); the how-tos, limitations,
  first-fds-case and routing pages describe incomplete runs and exit
  status 2 (#442); the with/without-fire study and the cognitive-map
  memory example are re-run on the current code (#391).
