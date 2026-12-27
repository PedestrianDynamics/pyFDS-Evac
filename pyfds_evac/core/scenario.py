"""Standalone helpers for loading and running JuPedSim web-UI scenario JSON files.

No dependency on the web backend — only JuPedSim, Shapely, and NumPy.

Usage::

    from pyfds_evac.core.scenario import load_scenario, run_scenario

    scenario = load_scenario("scenario.zip")
    print(scenario.summary())

    result = run_scenario(scenario)
    print(result.metrics)

    df = result.trajectory_dataframe()
"""

import contextlib
import hashlib
import json
import logging
import math
import os
import pathlib
import sqlite3
import tempfile
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, NamedTuple

try:
    import jupedsim as jps
except ModuleNotFoundError:
    jps = None
from shapely import wkt
from shapely.geometry import Polygon

from pyfds_evac.config import messages
from pyfds_evac.config.parameters import seed_out_of_range

if TYPE_CHECKING:
    from .fed import DefaultFedModel, DefaultHeatFedModel, TenabilityConfig
    from .plan_view import FrameRecorder
    from .smoke_speed import SmokeSpeedModel
    from .visibility import VisibilityModel

from .agent_params import (
    SpawnConfigError,
    _normalize_flow_schedule_entry,
    _normalized_flow_schedule,
    _spawn_value,
    check_distribution_values,
    deck_default_number,
    max_agent_radius,
    parameters_as_dict,
    warn_unknown_parameter_keys,
    warn_unknown_scenario_keys,
)
from .agent_seed import (
    INITIAL_ORIGIN,
    PURPOSE_FAMILIARITY,
    PURPOSE_INCAP_GAS,
    PURPOSE_INCAP_HEAT,
    PURPOSE_MODEL_RNG,
    PURPOSE_TARGET,
    PURPOSE_VARIANT,
    SEEDING_SCHEME,
    SpawnKey,
    SpawnKeyError,
    agent_rng,
    assign_spawn_key,
    commit_spawn_key,
    lookup_spawn_key,
    model_seed,
    pending_spawn_key,
    stagger_index,
    steering_seeds,
)
from .cognitive_map import (
    DEFAULT_NO_KNOWN_EXIT,
    LEARN_LOOK,
    AgentCognitiveMap,
    distribution_entrances,
    distribution_familiarities,
    distribution_no_known_exit,
    expand_from_visibility,
    expand_on_arrival,
    init_cognitive_map,
    no_known_exit_mode,
    stranded_distributions,
    unreachable_known_exits,
)
from .deadlock import Deadlock, DeadlockDetector
from .direct_steering_runtime import (
    active_steering_zones,
    advance_path_target,
    assign_agent_target,
    ensure_agent_speed_state,
    extract_agent_xy,
    get_agent_desired_speed,
    look_timeout_s,
    reached_node_point,
    reached_stage,
    sample_wait_time,
    set_agent_desired_speed,
    set_agent_fic_factor,
    set_agent_smoke_factor,
    update_checkpoint_speed,
)
from .exit_queue import ExitQueueIndex
from .exit_reach import exit_reach_warning
from .exposure_summary import ExposureSummaryConfig, summarise_exposure
from .fds_coverage import (
    apply_coverage_policy,
    check_fds_coverage,
    count_outside,
    domain_fields,
    in_fds_domain,
    model_samplers,
    route_length_outside,
)
from .fds_sampling import FdsDataError, FdsHorizonError
from .fed import (
    DefaultFedInputs,
    HeatFedInputs,
    default_fed_components,
    default_fic,
    heat_endpoint_row_fields,
    heat_flux_row_fields,
    heat_humidity_summary,
    irritant_speed_fraction,
    sample_heat_incapacitation_threshold,
    sample_incapacitation_threshold,
)
from .manifest import (
    fds_dir_from_models,
    manifest_path_for,
    run_settings,
    write_manifest,
)
from .route_graph import (
    AgentRouteState,
    RerouteConfig,
    RouteCostConfig,
    RouteSwitch,
    StageGraph,
    _active_path,
    _anchor_allows,
    _cost_config,
    adopt_heading_exit,
    check_removed_routing_keys,
    compute_eval_offset,
    count_route_switches,
    end_look,
    evaluate_and_reroute,
    free_nodes,
    hard_nodes,
    look_radius,
    looking,
    preference_nodes,
    rank_routes,
    reroute_agent,
    should_reevaluate,
    stage_closed,
    terminal_exit,
    warn_unknown_routing_keys,
    with_only_exits,
    with_rival_edges,
)
from .smoke_speed import ConstantExtinctionField, sample_accepts_free_speed
from .time_step import TIME_EPS_S, checked_dt, large_step_warning, output_stride

_logger = logging.getLogger(__name__)
_ZERO_EXTINCTION = ConstantExtinctionField(0.0)


# Route-side FED-rate reads a run remembers (#243). Keyed on the nearest
# frame of every gas slice the model reads and the exact point, so an
# entry is what a fresh read would give once a point's value depends on
# frame and point alone (#239). The bound only limits memory: when full
# the memo is cleared and refilled.
_FED_RATE_MEMO_SIZE = 262144
# Longest period between two reroute passes, in simulated seconds (#660).
REROUTE_CHECK_PERIOD_S = 1.0


class _FedRateAdapter:
    """Adapt DefaultFedModel to the FedRateSampler protocol.

    With *memo* the rate read at a point is stored under the frame index
    of every slice the model reads at that time; a later read at the same
    point and frames returns it without sampling. The horizon check of
    each slice runs on every read, hit or miss, through ``_time_index``.
    A model that reads no FDS slice is never memoised.
    """

    def __init__(self, model, *, memo: bool = True):
        self._model = model
        self._samplers = model_samplers(model)
        # The last frame of the FDS slices the model reads; route foresight
        # reads no later (#666). A model on no FDS slice has no end.
        self.end_time_s = min((s.end_time_s for s in self._samplers), default=math.inf)
        self.memo = bool(memo) and bool(self._samplers)
        self._memo: dict[tuple[tuple[int, ...], float, float], float] = {}
        self.hits = 0
        self.misses = 0
        self.clears = 0

    def sample_fed_rate(self, time_s: float, x: float, y: float) -> float:
        if not self.memo:
            _, rate = self._model.sample_rate(time_s, x, y)
            return rate
        frames = tuple(s._time_index(float(time_s)) for s in self._samplers)
        key = (frames, x, y)
        rate = self._memo.get(key)
        if rate is not None:
            self.hits += 1
            return rate
        self.misses += 1
        _, rate = self._model.sample_rate(time_s, x, y)
        if len(self._memo) >= _FED_RATE_MEMO_SIZE:
            self._memo.clear()
            self.clears += 1
        self._memo[key] = rate
        return rate


def _fed_rate_memo_flag(routing: Mapping[str, Any] | None) -> bool:
    """``routing.fed_rate_memo``: true unless the scenario says false."""
    value = (routing or {}).get("fed_rate_memo", True)
    if not isinstance(value, bool):
        raise ValueError(f"routing.fed_rate_memo must be true or false, got {value!r}")
    return value


# ---------------------------------------------------------------------------
# Model factory
# ---------------------------------------------------------------------------

# JuPedSim 1.4.2 SocialForceModel defaults: body force k and friction kappa.
SFM_DEFAULT_BODY_FORCE = 120000.0
SFM_DEFAULT_FRICTION = 240000.0


def sfm_parameter(params: Mapping[str, Any], key: str, default: float) -> float:
    """An ``sfm_*`` deck value: finite and non-negative, else ValueError."""
    value = params.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"SocialForceModel: {key}={value!r} is not a number")
    if not math.isfinite(value) or value < 0:
        raise ValueError(
            f"SocialForceModel: {key}={value!r} must be finite and non-negative"
        )
    return float(value)


def sfm_model_settings(params: Mapping[str, Any]) -> dict[str, Any]:
    """The SocialForceModel's model-level parameters a deck yields.

    ``body_force`` is ``sfm_body_force`` (default 120000). ``friction`` is
    what JuPedSim receives: always 0, see the workaround below.
    ``friction_requested`` is ``sfm_friction`` or JuPedSim's default 240000
    when the key is missing; ``friction_clamped`` says it was set to 0.

    Workaround (#635): JuPedSim <= 1.4.2, and master until
    PedestrianDynamics/jupedsim#1677 is merged, applies the wall friction
    term with the wrong sign, so an agent sliding along a wall speeds up
    instead of slowing down. JuPedSim has one friction for agents and
    walls, so the agent-agent friction is lost too. Regression tests:
    ``tests/test_sfm_params.py`` (the clamp, and the strict-xfail canary
    ``test_jupedsim_wall_friction_sign_canary``). Remove the clamp when a
    JuPedSim release containing #1677 is pinned in ``pyproject.toml``.
    """
    body_force = sfm_parameter(params, "sfm_body_force", SFM_DEFAULT_BODY_FORCE)
    requested = sfm_parameter(params, "sfm_friction", SFM_DEFAULT_FRICTION)
    return {
        "body_force": body_force,
        "friction": 0.0,
        "friction_requested": requested,
        "friction_clamped": requested > 0,
    }


def _build_social_force_model(params: Mapping[str, Any], _seed: int | None = None):
    """SocialForceModel from ``sfm_body_force``, with friction clamped to 0."""
    settings = sfm_model_settings(params)
    if "sfm_friction" in params and settings["friction_clamped"]:
        _logger.warning(
            "SocialForceModel: sfm_friction=%g is set to 0, because JuPedSim "
            "applies wall friction with the wrong sign "
            "(PedestrianDynamics/jupedsim#1677, pyFDS-Evac #635).",
            settings["friction_requested"],
        )
    return jps.SocialForceModel(
        body_force=settings["body_force"], friction=settings["friction"]
    )


# Model parameters a scenario can set, with the value used when it does not.
# Each default is either JuPedSim 1.4.2's own, repeated here so a run is
# pinned against an upstream change, or a pyFDS-Evac choice, marked as such
# with its source. Values a scenario cannot set keep JuPedSim's defaults.
_MODEL_BUILDERS = {
    "CollisionFreeSpeedModel": lambda p, _seed: jps.CollisionFreeSpeedModel(
        # pyFDS-Evac choice: JuPedSim's default is 8.0; 2.6 is the value the
        # clear-air movement study ran with (models/movement, #757).
        strength_neighbor_repulsion=p.get("strength_neighbor_repulsion", 2.6),
        # JuPedSim default.
        range_neighbor_repulsion=p.get("range_neighbor_repulsion", 0.1),
    ),
    # V2 carries the repulsion parameters per agent, not on the model, so its
    # constructor takes nothing; create_agent_parameters supplies them.
    "CollisionFreeSpeedModelV2": lambda p, _seed: jps.CollisionFreeSpeedModelV2(),
    # Takes no model-level parameters a scenario sets. JuPedSim draws its
    # rng_seed once per process, so it is derived from the run seed (#758).
    "AnticipationVelocityModel": lambda p, seed: jps.AnticipationVelocityModel(
        rng_seed=model_seed(seed, PURPOSE_MODEL_RNG)
    ),
    # All JuPedSim defaults.
    "GeneralizedCentrifugalForceModel": lambda p, _seed: (
        jps.GeneralizedCentrifugalForceModel(
            strength_neighbor_repulsion=p.get("gcfm_strength_neighbor_repulsion", 0.3),
            strength_geometry_repulsion=p.get("gcfm_strength_geometry_repulsion", 0.2),
            max_neighbor_interaction_distance=p.get(
                "gcfm_max_neighbor_interaction_distance", 2.0
            ),
            max_geometry_interaction_distance=p.get(
                "gcfm_max_geometry_interaction_distance", 2.0
            ),
            max_neighbor_repulsion_force=p.get(
                "gcfm_max_neighbor_repulsion_force", 9.0
            ),
            max_geometry_repulsion_force=p.get(
                "gcfm_max_geometry_repulsion_force", 3.0
            ),
        )
    ),
    "SocialForceModel": _build_social_force_model,
    # All JuPedSim defaults.
    "WarpDriverModel": lambda p, _seed: jps.WarpDriverModel(
        time_horizon=p.get("time_horizon", 2.0),
        step_size=p.get("step_size", 0.5),
        sigma=p.get("sigma", 0.3),
        time_uncertainty=p.get("time_uncertainty", 0.5),
        velocity_uncertainty_x=p.get("velocity_uncertainty_x", 0.2),
        velocity_uncertainty_y=p.get("velocity_uncertainty_y", 0.2),
    ),
}


def _build_model(model_type: str, sim_params: dict, seed: int | None = None):
    """Construct the configured JuPedSim operational model.

    *seed* is the run seed; only models with their own random stream use it.
    """
    _require_jupedsim()
    builder = _MODEL_BUILDERS.get(model_type)
    if builder is None:
        raise ValueError(
            f"Unknown model type: {model_type}. Available: {list(_MODEL_BUILDERS)}"
        )
    return builder(sim_params, seed)


def _require_jupedsim():
    """Fail with a clear error when JuPedSim is not installed."""
    if jps is None:
        raise ModuleNotFoundError(
            "jupedsim is required to run scenarios. Install project dependencies first."
        )


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _remove_run_files(output_file: str) -> None:
    """Remove a failed run's temporary trajectory and its manifest, if present.

    A removal error is ignored so that the run's own exception propagates.
    """
    for path in (pathlib.Path(output_file), manifest_path_for(output_file)):
        with contextlib.suppress(OSError):
            path.unlink(missing_ok=True)


def _distribution_agent_budget(dist: dict, default_number: int = 0) -> int:
    """Return the total number of agents implied by one distribution.

    *default_number* counts a distribution that sets no ``number``; the
    views pass the run's default, :func:`deck_default_number` (#647).
    """
    params = parameters_as_dict(dist.get("parameters")) or {}
    try:
        schedule = _normalized_flow_schedule(params)
    except SpawnConfigError as error:
        raise SpawnConfigError(f"flow_schedule: {error}") from error
    if schedule:
        initial = params.get("initial_number")
        if initial is None:
            initial = 0
        else:
            try:
                initial = _spawn_value("number", initial, "initial_number")
            except ValueError as error:
                raise SpawnConfigError(str(error)) from error
        return initial + sum(entry["number"] for entry in schedule)
    return int(params.get("number", default_number) or 0)


def _writable_parameters(dist: dict) -> dict:
    """``dist["parameters"]`` as a dict that a setter can update (#644).

    A JSON-encoded string is replaced by the object it encodes; a missing,
    ``null`` or unparseable value by an empty one, which is how the run
    reads it.
    """
    params = parameters_as_dict(dist.get("parameters")) or {}
    dist["parameters"] = params
    return params


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------


@dataclass
class Scenario:
    """A loaded scenario ready for inspection and execution."""

    raw: dict[str, Any]
    walkable_area_wkt: str
    model_type: str
    seed: int
    sim_params: dict[str, Any]
    source_path: str | None = None

    _walkable_polygon: Any = field(default=None, repr=False)

    def __post_init__(self):
        self._walkable_polygon = wkt.loads(self.walkable_area_wkt)
        self._sync_runtime_to_raw()

    @property
    def walkable_polygon(self):
        return self._walkable_polygon

    @property
    def max_simulation_time(self) -> float:
        return self.sim_params.get("max_simulation_time", 300)

    @property
    def exits(self) -> dict[str, Any]:
        return self.raw.get("exits", {})

    @property
    def distributions(self) -> dict[str, Any]:
        return self.raw.get("distributions", {})

    @property
    def stages(self) -> dict[str, Any]:
        return self.raw.get("checkpoints", {})

    @property
    def zones(self) -> dict[str, Any]:
        return self.raw.get("zones", {})

    @property
    def journeys(self) -> list[dict[str, Any]]:
        return self.raw.get("journeys", [])

    def _simulation_settings(self) -> dict[str, Any]:
        config = self.raw.setdefault("config", {})
        return config.setdefault("simulation_settings", {})

    def _simulation_params(self) -> dict[str, Any]:
        settings = self._simulation_settings()
        return settings.setdefault("simulationParams", {})

    def _sync_runtime_to_raw(self) -> None:
        settings = self._simulation_settings()
        settings["baseSeed"] = self.seed
        params = self._simulation_params()
        params.update(self.sim_params)
        params["model_type"] = self.model_type

    def _agent_budget(self, dist_id: str, dist: dict, default_number: int) -> int:
        """Agents the run places for one distribution, at the start and later.

        A percentage mode counts a share of its clipped area's capacity, as
        the run does (#436); every other mode is read from the parameters.
        """
        from .simulation_init import _percentage_spawn_count

        count = _percentage_spawn_count(
            self.raw,
            dist_id,
            self.walkable_polygon,
            SimpleNamespace(**self.sim_params),
        )
        if count is not None:
            return count
        try:
            return _distribution_agent_budget(dist, default_number)
        except SpawnConfigError as error:
            raise SpawnConfigError(f"Distribution {dist_id!r}: {error}") from error

    def summary(self) -> str:
        default_number = deck_default_number(self.sim_params)
        total_agents = sum(
            self._agent_budget(did, d, default_number)
            for did, d in self.distributions.items()
        )
        journey_sequence = []
        journeys = self.raw.get("journeys", [])
        if journeys:
            journey_sequence = list(journeys[0].get("stages", []))
        lines = [
            f"Scenario: {self.source_path or '(in-memory)'}",
            f"  Model:         {self.model_type}",
            f"  Seed:          {self.seed}",
            f"  Max time:      {self.max_simulation_time}s",
            f"  Exits:         {len(self.exits)}",
            f"  Distributions: {len(self.distributions)}",
            f"  Stages:        {len(self.stages)}",
            f"  Zones:         {len(self.zones)}",
            f"  Journeys:      {len(self.journeys)}",
            f"  Agents:        ~{total_agents}",
        ]
        if journey_sequence:
            checkpoint_count = sum(
                stage.startswith("jps-checkpoints_") for stage in journey_sequence
            )
            exit_count = sum(
                stage.startswith("jps-exits_") for stage in journey_sequence
            )
            distribution_count = sum(
                stage in self.distributions for stage in journey_sequence
            )
            lines.append(f"  Journey elems: {len(journey_sequence)}")
            lines.append(
                "  Route:         "
                f"{distribution_count} distribution, "
                f"{checkpoint_count} checkpoint, "
                f"{exit_count} exit"
            )
            lines.append(f"  Sequence:      {' -> '.join(journey_sequence)}")
        for dist_id, dist in self.distributions.items():
            params = parameters_as_dict(dist.get("parameters")) or {}
            flow = params.get("use_flow_spawning", False)
            n = self._agent_budget(dist_id, dist, default_number)
            upper = params.get("distribution_mode") in ("fill_area", "until_full")
            count = f"up to {n}" if upper and not params.get("flow_schedule") else n
            tag = (
                f" (flow: {params.get('flow_start_time', 0)}-{params.get('flow_end_time', 10)}s)"
                if flow
                else ""
            )
            schedule = _normalized_flow_schedule(params)
            if schedule:
                initial = int(params.get("initial_number") or 0)
                windows = ", ".join(
                    f"{w['number']} in {w['flow_start_time']:g}-{w['flow_end_time']:g}s"
                    for w in schedule
                )
                tag = f" ({initial} at the start, flow: {windows})"
            lines.append(f"    {dist_id}: {count} agents{tag}")
        return "\n".join(lines)

    def plot(self, ax=None):
        """Plot the scenario geometry with labeled distributions, exits, zones, and checkpoints.

        Returns the matplotlib Axes so callers can further customise the figure.
        """
        import matplotlib.pyplot as plt
        from matplotlib.patches import Polygon as MplPolygon

        if ax is None:
            _, ax = plt.subplots(figsize=(12, 7), constrained_layout=True)

        # Walkable area (exterior + interior holes as walls)
        from matplotlib.patches import PathPatch
        from matplotlib.path import Path as MplPath

        exterior_coords = list(self.walkable_polygon.exterior.coords)
        codes = (
            [MplPath.MOVETO]
            + [MplPath.LINETO] * (len(exterior_coords) - 2)
            + [MplPath.CLOSEPOLY]
        )
        verts = list(exterior_coords)

        for interior in self.walkable_polygon.interiors:
            hole_coords = list(interior.coords)
            codes += (
                [MplPath.MOVETO]
                + [MplPath.LINETO] * (len(hole_coords) - 2)
                + [MplPath.CLOSEPOLY]
            )
            verts += list(hole_coords)

        path = MplPath(verts, codes)
        patch = PathPatch(
            path,
            facecolor="#f0f0ec",
            edgecolor="#3a3a3a",
            linewidth=1.5,
            alpha=0.5,
            zorder=0,
        )
        ax.add_patch(patch)

        # Draw wall outlines explicitly
        wx, wy = self.walkable_polygon.exterior.xy
        ax.plot(wx, wy, color="#3a3a3a", linewidth=1.5, zorder=1)
        for interior in self.walkable_polygon.interiors:
            ix, iy = interior.xy
            ax.plot(ix, iy, color="#3a3a3a", linewidth=1.5, zorder=1)

        palette = {
            "distribution": "#2563EB",
            "exit": "#DC2626",
            "zone": "#059669",
            "checkpoint": "#D97706",
        }

        def _plot_element(coords, color, label, alpha=0.35):
            poly = MplPolygon(
                coords[:-1],
                closed=True,
                facecolor=color,
                edgecolor=color,
                alpha=alpha,
                linewidth=1.5,
                zorder=2,
            )
            ax.add_patch(poly)
            cx = sum(c[0] for c in coords[:-1]) / max(len(coords) - 1, 1)
            cy = sum(c[1] for c in coords[:-1]) / max(len(coords) - 1, 1)
            ax.text(
                cx,
                cy,
                label,
                ha="center",
                va="center",
                fontsize=8,
                fontweight="bold",
                color=color,
                zorder=3,
            )

        default_number = deck_default_number(self.sim_params)
        for i, (did, d) in enumerate(self.distributions.items()):
            n = self._agent_budget(did, d, default_number)
            _plot_element(d["coordinates"], palette["distribution"], f"D{i}\n({n} ag)")

        for i, (eid, e) in enumerate(self.exits.items()):
            _plot_element(e["coordinates"], palette["exit"], f"E{i}", alpha=0.5)

        for i, (zid, z) in enumerate(self.zones.items()):
            sf = z.get("speed_factor", 1.0)
            _plot_element(
                z["coordinates"], palette["zone"], f"Z{i}\n(sf={sf})", alpha=0.25
            )

        for i, (sid, s) in enumerate(self.stages.items()):
            wt = s.get("waiting_time", 0.0)
            _plot_element(
                s["coordinates"], palette["checkpoint"], f"C{i}\n(w={wt}s)", alpha=0.3
            )

        # Legend
        from matplotlib.patches import Patch

        handles = []
        if self.distributions:
            handles.append(
                Patch(
                    facecolor=palette["distribution"], alpha=0.35, label="Distribution"
                )
            )
        if self.exits:
            handles.append(Patch(facecolor=palette["exit"], alpha=0.5, label="Exit"))
        if self.zones:
            handles.append(Patch(facecolor=palette["zone"], alpha=0.25, label="Zone"))
        if self.stages:
            handles.append(
                Patch(facecolor=palette["checkpoint"], alpha=0.3, label="Checkpoint")
            )
        if handles:
            ax.legend(handles=handles, loc="best", frameon=False, fontsize=9)

        ax.set_aspect("equal")
        ax.set_xlabel("x [m]")
        ax.set_ylabel("y [m]")
        ax.set_title(f"Scenario: {self.source_path or '(in-memory)'}", pad=10)
        ax.grid(True, linestyle="--", linewidth=0.5, alpha=0.3)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        return ax

    # -- resolver helpers (private) -----------------------------------------

    def _resolve_distribution_id(self, id: int | str) -> str:
        """Accept an int index or string key for a distribution."""
        if isinstance(id, int):
            keys = list(self.distributions.keys())
            if id < 0 or id >= len(keys):
                raise IndexError(
                    f"Distribution index {id} out of range. "
                    f"Available indices: 0..{len(keys) - 1}"
                )
            return keys[id]
        if id not in self.distributions:
            raise KeyError(
                f"Distribution '{id}' not found. "
                f"Available: {list(self.distributions.keys())}"
            )
        return id

    def _resolve_zone_id(self, id: int | str) -> str:
        """Accept an int index or string key for a zone."""
        if isinstance(id, int):
            keys = list(self.zones.keys())
            if id < 0 or id >= len(keys):
                raise IndexError(
                    f"Zone index {id} out of range. "
                    f"Available indices: 0..{len(keys) - 1}"
                )
            return keys[id]
        if id not in self.zones:
            raise KeyError(
                f"Zone '{id}' not found. Available: {list(self.zones.keys())}"
            )
        return id

    def _resolve_stage_id(self, id: int | str) -> str:
        """Accept an int index or string key for a stage/checkpoint."""
        if isinstance(id, int):
            keys = list(self.stages.keys())
            if id < 0 or id >= len(keys):
                raise IndexError(
                    f"Stage index {id} out of range. "
                    f"Available indices: 0..{len(keys) - 1}"
                )
            return keys[id]
        if id not in self.stages:
            raise KeyError(
                f"Stage '{id}' not found. Available: {list(self.stages.keys())}"
            )
        return id

    # -- discovery methods ---------------------------------------------------

    def list_distributions(self) -> list[dict]:
        """Return a list of ``{"index", "id", "agents", "flow"}`` dicts."""
        result = []
        default_number = deck_default_number(self.sim_params)
        for i, (did, d) in enumerate(self.distributions.items()):
            params = parameters_as_dict(d.get("parameters")) or {}
            result.append(
                {
                    "index": i,
                    "id": did,
                    "agents": self._agent_budget(did, d, default_number),
                    "flow": params.get("use_flow_spawning", False)
                    or bool(params.get("flow_schedule")),
                }
            )
        return result

    def list_zones(self) -> list[dict]:
        """Return a list of ``{"index", "id", "speed_factor"}`` dicts."""
        result = []
        for i, (zid, z) in enumerate(self.zones.items()):
            result.append(
                {
                    "index": i,
                    "id": zid,
                    "speed_factor": z.get("speed_factor", 1.0),
                }
            )
        return result

    def list_stages(self) -> list[dict]:
        """Return a list of ``{"index", "id", "waiting_time"}`` dicts."""
        result = []
        for i, (sid, s) in enumerate(self.stages.items()):
            result.append(
                {
                    "index": i,
                    "id": sid,
                    "waiting_time": s.get("waiting_time", 0.0),
                }
            )
        return result

    # -- copy ----------------------------------------------------------------

    def copy(self, **overrides) -> "Scenario":
        """Return an independent deep copy of this scenario, with optional field overrides."""
        import copy

        clone = copy.deepcopy(self)
        for key, value in overrides.items():
            if not hasattr(clone, key):
                raise AttributeError(f"Scenario has no attribute '{key}'")
            setattr(clone, key, value)
        if "walkable_area_wkt" in overrides:
            clone._walkable_polygon = wkt.loads(clone.walkable_area_wkt)
        clone._sync_runtime_to_raw()
        return clone

    # -- setters -------------------------------------------------------------

    def set_agent_count(self, distribution_id: int | str, count: int):
        distribution_id = self._resolve_distribution_id(distribution_id)
        if not isinstance(count, int) or count <= 0:
            raise ValueError(f"count must be a positive integer, got {count!r}")
        params = _writable_parameters(self.distributions[distribution_id])
        params["number"] = count
        params["distribution_mode"] = "by_number"

    def set_seed(self, seed: int):
        if not isinstance(seed, int) or seed < 0:
            raise ValueError(f"seed must be a non-negative integer, got {seed!r}")
        self.seed = seed
        self._simulation_settings()["baseSeed"] = seed

    def set_max_time(self, seconds: float):
        if not isinstance(seconds, (int, float)) or seconds <= 0:
            raise ValueError(f"seconds must be a positive number, got {seconds!r}")
        self.sim_params["max_simulation_time"] = seconds
        self._simulation_params()["max_simulation_time"] = seconds

    def set_model_type(self, model_type: str):
        if model_type not in _MODEL_BUILDERS:
            raise ValueError(
                f"Unknown model: {model_type}. Available: {list(_MODEL_BUILDERS)}"
            )
        self.model_type = model_type
        self.sim_params["model_type"] = model_type
        self._simulation_params()["model_type"] = model_type

    def set_model_params(self, **kwargs):
        """Set model-specific parameters (e.g. strength_neighbor_repulsion, range_neighbor_repulsion)."""
        for key, value in kwargs.items():
            if isinstance(value, (int, float)) and value < 0:
                raise ValueError(
                    f"Numeric parameter '{key}' must be non-negative, got {value}"
                )
        self.sim_params.update(kwargs)
        self._simulation_params().update(kwargs)

    def set_agent_params(self, distribution_id: int | str, **kwargs):
        """Set agent parameters for a distribution.

        Supported keys: radius, desired_speed (or v0), radius_distribution,
        radius_std, desired_speed_distribution (or v0_distribution),
        desired_speed_std (or v0_std), use_flow_spawning, flow_start_time,
        flow_end_time, distribution_mode, number.
        """
        distribution_id = self._resolve_distribution_id(distribution_id)
        speed_value = kwargs.get("desired_speed", kwargs.get("v0"))
        speed_std_value = kwargs.get("desired_speed_std", kwargs.get("v0_std"))
        speed_dist_value = kwargs.get(
            "desired_speed_distribution",
            kwargs.get("v0_distribution"),
        )
        if "radius" in kwargs:
            r = kwargs["radius"]
            if not isinstance(r, (int, float)) or r <= 0 or r > 1.0:
                raise ValueError(f"radius must be in (0, 1.0], got {r!r}")
        if speed_value is not None:
            if (
                not isinstance(speed_value, (int, float))
                or speed_value <= 0
                or speed_value > 5.0
            ):
                raise ValueError(
                    f"desired_speed/v0 must be in (0, 5.0], got {speed_value!r}"
                )
        if speed_std_value is not None:
            if not isinstance(speed_std_value, (int, float)) or speed_std_value < 0:
                raise ValueError(
                    f"desired_speed_std/v0_std must be non-negative, got {speed_std_value!r}"
                )
        if speed_dist_value is not None:
            if speed_dist_value not in {"constant", "gaussian"}:
                raise ValueError(
                    f"desired_speed_distribution/v0_distribution must be 'constant' or 'gaussian', got {speed_dist_value!r}"
                )
        if "number" in kwargs:
            n = kwargs["number"]
            if not isinstance(n, int) or n <= 0:
                raise ValueError(f"number must be a positive integer, got {n!r}")
        params = _writable_parameters(self.distributions[distribution_id])
        params.update(kwargs)
        if speed_value is not None:
            params["desired_speed"] = speed_value
            params["v0"] = speed_value
        if speed_std_value is not None:
            params["desired_speed_std"] = speed_std_value
            params["v0_std"] = speed_std_value
        if speed_dist_value is not None:
            params["desired_speed_distribution"] = speed_dist_value
            params["v0_distribution"] = speed_dist_value

    def set_flow_schedule(
        self,
        distribution_id: int | str,
        schedule: list[dict],
        *,
        keep_initial_agents: bool = False,
    ):
        """Attach a time-windowed inflow schedule to one source distribution."""
        distribution_id = self._resolve_distribution_id(distribution_id)
        if not isinstance(schedule, list) or not schedule:
            raise ValueError(
                "schedule must be a non-empty list of flow schedule entries"
            )

        normalized_schedule = [
            _normalize_flow_schedule_entry(entry) for entry in schedule
        ]
        normalized_schedule.sort(
            key=lambda entry: (entry["flow_start_time"], entry["flow_end_time"])
        )

        params = _writable_parameters(self.distributions[distribution_id])

        if keep_initial_agents:
            params["initial_number"] = int(params.get("number", 0) or 0)
        else:
            params.pop("initial_number", None)

        params["flow_schedule"] = normalized_schedule
        params["use_flow_spawning"] = True
        params["distribution_mode"] = "by_number"
        params["number"] = sum(entry["number"] for entry in normalized_schedule)
        params["flow_start_time"] = normalized_schedule[0]["flow_start_time"]
        params["flow_end_time"] = normalized_schedule[-1]["flow_end_time"]

    def set_zone_speed_factor(self, zone_id: int | str, factor: float):
        """Set the speed factor for a zone."""
        zone_id = self._resolve_zone_id(zone_id)
        if not isinstance(factor, (int, float)) or factor < 0:
            raise ValueError(f"factor must be non-negative, got {factor!r}")
        self.zones[zone_id]["speed_factor"] = factor

    def set_checkpoint_waiting_time(
        self, checkpoint_id: int | str, waiting_time: float
    ):
        """Set the waiting time for a checkpoint/stage."""
        checkpoint_id = self._resolve_stage_id(checkpoint_id)
        if not isinstance(waiting_time, (int, float)) or waiting_time < 0:
            raise ValueError(f"waiting_time must be non-negative, got {waiting_time!r}")
        self.stages[checkpoint_id]["waiting_time"] = waiting_time


def _not_spawned(has_flow: bool, numbers: list, counters: list) -> int:
    """Flow agents still to enter."""
    return max(0, sum(numbers) - sum(counters)) if has_flow else 0


class _OutcomeCounts(NamedTuple):
    """The agent counts of a finished run."""

    total: int
    evacuated: int
    not_spawned: int
    completed: bool


def _outcome_counts(
    initial: int,
    has_flow: bool,
    numbers: list,
    counters: list,
    remaining: int,
) -> _OutcomeCounts:
    """Count the agents of a finished run.

    ``total`` is the agents that entered, ``evacuated`` those that entered and
    left, and ``not_spawned`` the flow agents that never entered: cut off by
    the time limit, or still without a free position when their window
    closed. A run is complete only when every agent has entered and left; one
    stopped by the time limit with agents inside or still to enter, or emptied
    after its flow windows closed with agents still to enter, is incomplete
    (#139, #434, #742).
    """
    total = initial + (sum(counters) if has_flow else 0)
    not_spawned = _not_spawned(has_flow, numbers, counters)
    return _OutcomeCounts(
        total=total,
        evacuated=total - remaining,
        not_spawned=not_spawned,
        completed=remaining == 0 and not_spawned == 0,
    )


def _mobile_positions(
    simulation: Any, incapacitated: set[int]
) -> dict[int, tuple[float, float]]:
    """Position of every agent inside that is not incapacitated (#760)."""
    return {
        int(agent.id): (float(agent.position[0]), float(agent.position[1]))
        for agent in simulation.agents()
        if int(agent.id) not in incapacitated
    }


def _threshold_reach_s(
    now_s: float, cumulative: float, rate_per_min: float, threshold: float
) -> float:
    """Time at which a dose at *rate_per_min* reaches *threshold*; inf at rate 0 (#988)."""
    if rate_per_min <= 0.0:
        return math.inf
    return now_s + max(0.0, threshold - cumulative) / rate_per_min * 60.0


def _agents_reaching_threshold(
    positions: Mapping[int, tuple[float, float]],
    reach_s: Mapping[int, float],
    t_max_s: float,
) -> list[int]:
    """The stuck agents (ids of *positions*) whose dose reaches its threshold by *t_max_s* (#988)."""
    return [a for a in positions if reach_s.get(a, math.inf) <= t_max_s]


def _deadlock_held(
    simulation: Any,
    incapacitated: set[int],
    premovement_times: Mapping[int, dict[str, Any]],
    agent_wait_info: Mapping[int, dict[str, Any]],
) -> bool:
    """Whether a mobile agent inside stands still by design and may move later.

    That is an agent in pre-movement, waiting at a stage, idle (stopped by the
    reroute pass until a decision gives it somewhere to go), or with a desired
    speed of zero (a stationary occupant, or a speed factor of 0 in a zone).
    Such an agent keeps the deadlock rule from firing (#760).
    """
    for agent in simulation.agents():
        agent_id = int(agent.id)
        if agent_id in incapacitated:
            continue
        if not premovement_times.get(agent_id, {}).get("activated", True):
            return True
        if agent_wait_info.get(agent_id, {}).get("state") in ("waiting", "idle"):
            return True
        if (get_agent_desired_speed(agent) or 0.0) <= 0.0:
            return True
    return False


def _hold_incapacitated_agent(
    simulation: Any,
    agent: Any,
    spawning_info: dict[str, Any],
    x: float,
    y: float,
) -> None:
    """Put an incapacitated agent on the direct-steering stage, targeting itself.

    Off a JuPedSim exit journey the agent cannot be removed at an exit, and
    its target is where it stands (#145, #593). Both ids come from the run
    setup, which always creates the stage and journey.
    """
    journey_id = spawning_info.get("global_ds_journey_id")
    stage_id = spawning_info.get("global_ds_stage_id")
    if journey_id is None or stage_id is None:
        raise RuntimeError(
            f"Cannot hold incapacitated agent {agent.id}: the run has no "
            "direct-steering journey to switch it to."
        )
    simulation.switch_agent_journey(int(agent.id), journey_id, stage_id)
    assign_agent_target(agent, (x, y))


def _flow_can_spawn(
    flow_distributions: list, numbers: list, counters: list, time_s: float
) -> bool:
    """Whether a flow source can still add an agent at or after *time_s*.

    True while one has agents still to enter and its window has not
    closed. Only the counts and the window decide: a source waiting for
    its window to open, or for a free position, keeps the run going.
    """
    return any(
        counters[source_id] < numbers[source_id] and time_s <= flow["end_time"]
        for source_id, flow in enumerate(flow_distributions)
    )


def _flow_source_due(
    flow: dict,
    frequency: float,
    number: int,
    counter: int,
    time_s: float,
    margin: float = 0.0,
) -> bool:
    """Whether a flow source may try to add an agent at *time_s*.

    True while agents of the source are still to enter, its next spawn is
    due and its window is open; *margin* widens the test on each side.
    """
    if counter >= number:
        return False
    start = max(flow["start_time"], flow["start_time"] + counter * frequency)
    return bool(start - margin <= time_s <= flow["end_time"] + margin)


def _flow_spawn_due(
    flow_distributions: list,
    spawning: list,
    numbers: list,
    counters: list,
    time_s: float,
    dt: float,
) -> bool:
    """Whether a flow source may try to add an agent at *time_s*.

    The test of the spawn loop, widened by half a step on each side so
    that the rounding of the simulated time cannot miss a due attempt.
    """
    return any(
        _flow_source_due(
            flow,
            spawning[source_id][0],
            numbers[source_id],
            counters[source_id],
            time_s,
            dt / 2,
        )
        for source_id, flow in enumerate(flow_distributions)
        if source_id < len(spawning)
    )


def _defer_flow_spawn(deferred: dict, source_id: int, time_s: float) -> None:
    """Count a step at which flow source *source_id* found no free position."""
    count, first, _ = deferred.get(source_id, (0, time_s, time_s))
    deferred[source_id] = (count + 1, first, time_s)


def _flow_spawn_error(error, flow_dist, source_id, position) -> Exception:
    """Name the flow source and the candidate position *error* arose at (#753)."""
    kind = ValueError if isinstance(error, ValueError) else RuntimeError
    return kind(
        f"Flow spawning: '{flow_dist.get('dist_key')}' (source {source_id}) at "
        f"({float(position[0]):.3f}, {float(position[1]):.3f}): "
        f"{type(error).__name__}: {error}"
    )


def _deferred_spawn_lines(
    deferred: dict, flow_distributions: list, numbers: list, counters: list
) -> list[str]:
    """One line per flow source that had to wait for a free position (#710)."""
    lines = []
    for source_id, (count, first, last) in sorted(deferred.items()):
        key = flow_distributions[source_id].get("dist_key") or source_id
        lines.append(
            f"Flow spawning: '{key}' found no free position at {count} steps "
            f"between t={first:.2f} s and t={last:.2f} s; "
            f"{numbers[source_id] - counters[source_id]} of its "
            f"{numbers[source_id]} agents did not enter"
        )
    return lines


@dataclass(frozen=True)
class ProgressEvent:
    """A single progress sample emitted while a scenario runs.

    ``evacuated``/``total`` are agent counts, ``sim_time`` is the simulated
    clock in seconds, ``wall_time`` is real elapsed seconds since the run
    started, and ``pct`` is the integer evacuation percentage.
    ``incapacitated`` counts agents incapacitated so far and ``not_spawned``
    flow agents still to enter.
    Samples are taken while agents remain: when a run ends with the last
    agent leaving, the last event has ``evacuated < total``, so ``pct`` does
    not reach 100. In runs that end at the time limit or in deadlock, the
    last event is close to the final state. The final counts are in
    ``ScenarioResult``.
    """

    evacuated: int
    total: int
    sim_time: float
    wall_time: float
    pct: int
    incapacitated: int = 0
    not_spawned: int = 0


def pre_evacuation_rows(
    premovement_times: Mapping[int, dict[str, Any]],
) -> list[dict[str, Any]]:
    """One row per agent with a pre-movement time, in agent id order.

    ``movement_start_s`` is the simulation time the agent was released, or
    None if it never was (incapacitated first, or still held at the end).
    """
    return [
        {
            "agent_id": agent_id,
            "distribution": record["distribution"],
            "premovement_time_s": record["premovement_time"],
            "movement_start_s": record.get("movement_start_s"),
        }
        for agent_id, record in sorted(premovement_times.items())
    ]


# Called for each progress sample when supplied to ``run_scenario``.
ProgressCallback = Callable[[ProgressEvent], None]


@dataclass
class ScenarioResult:
    """Results from running a scenario."""

    metrics: dict[str, Any]
    sqlite_file: str | None = None
    smoke_history: list[dict[str, Any]] | None = None
    fed_history: list[dict[str, Any]] | None = None
    route_history: list[dict[str, Any]] | None = None
    route_cost_history: list[dict[str, Any]] | None = None
    cognitive_map_history: list[dict[str, Any]] | None = None
    # One row per exit an agent came to know: time_s, agent_id, exit_id, how
    # (#943); with collect_cognitive_map_history.
    knowledge_history: list[dict[str, Any]] | None = None
    manifest_file: str | None = None
    exit_history: list[dict[str, Any]] | None = None
    # What the run used (seed, models built); see
    # manifest.run_settings.
    run_settings: dict[str, Any] | None = None
    # Agents incapacitated during the run (gas or heat).
    agents_incapacitated: int = 0
    # One row per agent with a pre-movement time; see pre_evacuation_rows.
    pre_evacuation_times: list[dict[str, Any]] | None = None
    # Distribution key of every agent placed at the start (flow-spawned agents
    # are not listed).
    agent_distributions: dict[int, str] | None = None
    # Simulation time [s] at which JuPedSim removed each agent that left
    # through an exit; an agent still inside at the end has no entry.
    exit_times: dict[int, float] = field(default_factory=dict)
    # False when no heat model ran: the 20 degC in fed_history is ambient.
    heat_evaluated: bool = False

    def exposure_summary(
        self, config: ExposureSummaryConfig | None = None
    ) -> list[dict[str, Any]]:
        """One row per agent: first threshold crossings and their margins.

        See :mod:`pyfds_evac.core.exposure_summary`. Empty when the run kept
        neither a FED nor a smoke history.
        """
        if self.fed_history is None and self.smoke_history is None:
            return []
        return summarise_exposure(
            self.fed_history,
            self.smoke_history,
            self.exit_times,
            gas_evaluated=bool(self.metrics.get("fed_enabled")),
            heat_evaluated=self.heat_evaluated,
            config=config,
        )

    @property
    def success(self) -> bool:
        """True only when every agent entered and left before the time limit."""
        return self.metrics.get("success", False)

    @property
    def status(self) -> str:
        """``"completed"`` or ``"incomplete"``.

        Incomplete when agents were still inside at the time limit, or when
        flow agents never entered (see :attr:`end_reason`).
        """
        return str(self.metrics.get("status", "incomplete"))

    @property
    def end_reason(self) -> str | None:
        """Why the run stopped: ``"all_evacuated"``, ``"time_limit"``,
        ``"flows_closed"``, ``"all_mobile_left"`` or ``"deadlock"``.

        ``"flows_closed"``: the building emptied after the last flow window
        with agents still to enter had closed, before the time limit.
        ``"all_mobile_left"``: only incapacitated agents remain inside and
        no flow window is open; the run ends then, before the time limit.
        ``"deadlock"``: every mobile agent inside stood still over the
        deadlock window (:mod:`pyfds_evac.core.deadlock`); the run ends
        then, before the time limit.
        """
        return self.metrics.get("end_reason")

    @property
    def agents_not_spawned(self) -> int:
        """Flow agents that never entered.

        Cut off by the time limit, or without a free position in their
        spawn area when their flow window closed; such a run ends once the
        building is empty and no window is open.
        """
        return int(self.metrics.get("agents_not_spawned", 0))

    @property
    def fill_placement(self) -> dict[str, dict[str, int]]:
        """Per ``fill_area``/``until_full`` spawn area, ``placed`` of ``upper_bound``."""
        return dict(self.metrics.get("fill_placement", {}))

    @property
    def evacuation_time(self) -> float:
        return self.metrics.get("evacuation_time", 0.0)

    @property
    def total_agents(self) -> int:
        return self.metrics.get("total_agents", 0)

    @property
    def agents_evacuated(self) -> int:
        return self.metrics.get("agents_evacuated", 0)

    @property
    def agents_remaining(self) -> int:
        return self.metrics.get("agents_remaining", 0)

    @property
    def frame_rate(self) -> float:
        """Trajectory frame rate in frames per second (a frame every 0.1 s, whatever dt)."""
        return self.metrics.get("frame_rate", 10.0)

    @property
    def dt(self) -> float:
        """Simulation timestep in seconds."""
        return self.metrics.get("dt", 0.01)

    @property
    def seed(self) -> int:
        """Random seed used for this run."""
        return self.metrics.get("seed", 0)

    @property
    def walkable_polygon(self):
        """Walkable area as a Shapely Polygon (for pedpy analysis)."""
        return self.metrics.get("walkable_polygon")

    def trajectory_dataframe(self):
        """Load trajectory data into a pandas DataFrame.

        Columns: frame, id, x, y, ori_x, ori_y
        """
        import pandas as pd

        if not self.sqlite_file or not os.path.exists(self.sqlite_file):
            raise FileNotFoundError("No trajectory SQLite file available")

        con = sqlite3.connect(self.sqlite_file)
        try:
            df = pd.read_sql_query(
                "SELECT frame, id, pos_x AS x, pos_y AS y, ori_x, ori_y FROM trajectory_data",
                con,
            )
        finally:
            con.close()
        return df

    def cleanup(self):
        """Delete the temporary SQLite trajectory file and its manifest."""
        try:
            if self.sqlite_file and os.path.exists(self.sqlite_file):
                os.unlink(self.sqlite_file)
                self.sqlite_file = None
        finally:
            if self.manifest_file and os.path.exists(self.manifest_file):
                os.unlink(self.manifest_file)
                self.manifest_file = None


# The exit an agent's scripted plan ends at; route_graph owns it so the
# default route (#610) can follow the same plan.
_extract_terminal_exit = terminal_exit


def _no_known_exit(wait_info: dict) -> str:
    """The agent's no_known_exit mode (#610)."""
    return no_known_exit_mode(wait_info.get("no_known_exit"))


def _knowledge_rows(agent_id: int, cmap) -> list[dict[str, Any]]:
    """The ``knowledge_history`` rows of one agent's map (#943)."""
    return [
        {"time_s": time_s, "agent_id": agent_id, "exit_id": exit_id, "how": how}
        for time_s, exit_id, how in cmap.exit_events
    ]


def _sorted_knowledge(gone: list[dict[str, Any]], maps: dict) -> list[dict[str, Any]]:
    """*gone* plus the rows of the maps still held, by time then agent id."""
    rows = gone + [r for aid, cmap in maps.items() for r in _knowledge_rows(aid, cmap)]
    return sorted(rows, key=lambda r: (r["time_s"], r["agent_id"]))


def _known_nodes(cmap) -> frozenset[str] | None:
    """The nodes in *cmap*, for the switch label; None without a map."""
    return None if cmap is None else frozenset(cmap.known_nodes)


def _opens_later(graph: StageGraph, exit_id: str, time_s: float) -> bool:
    """Whether *exit_id* has not opened yet at *time_s*."""
    node = graph.nodes.get(exit_id)
    return (
        node is not None and node.open_from_s is not None and time_s < node.open_from_s
    )


def _default_route_row(time_s: float, agent_id: int, exit_id: str) -> dict[str, Any]:
    """Route-history row of an agent that takes the default route at spawn."""
    return {
        "time_s": round(float(time_s), 6),
        "agent_id": agent_id,
        "old_exit": "",
        "new_exit": exit_id,
        "old_cost": "",
        "new_cost": 0.0,
        "reason": "default_route",
    }


def _allocation_row(
    time_s: float, agent_id: int, allocated: str, held, best
) -> dict[str, Any]:
    """Route-history row of an agent that leaves its allocated exit at spawn.

    *held* is the allocated route as ranked, None when it was not ranked (its
    exit is closed or outside the agent's map); *best* is the rival taken.
    """
    return {
        "time_s": round(float(time_s), 6),
        "agent_id": agent_id,
        "old_exit": allocated,
        "new_exit": best.exit_id,
        "old_cost": "" if held is None else round(float(held.rank_cost), 4),
        "new_cost": round(float(best.rank_cost), 4),
        "reason": "allocation_preference",
    }


def _route_row(switch: RouteSwitch) -> dict[str, Any]:
    """Route-history row of an applied route switch."""
    return {
        "time_s": round(float(switch.time_s), 6),
        "agent_id": switch.agent_id,
        "old_exit": switch.old_exit or "",
        "new_exit": switch.new_exit,
        "old_cost": round(float(switch.old_cost), 4)
        if switch.old_cost is not None
        else "",
        "new_cost": round(float(switch.new_cost), 4),
        "reason": switch.reason,
    }


def _move_count(exit_counts: dict[str, int], old: str | None, new: str | None) -> None:
    """Move one agent's count in *exit_counts* from exit *old* to *new*."""
    if old == new:
        return
    if old in exit_counts:
        exit_counts[old] = max(0, exit_counts[old] - 1)
    if new in exit_counts:
        exit_counts[new] = exit_counts[new] + 1


def _may_enter(cmap: AgentCognitiveMap | None, wait_info: dict):
    """Which stages a scripted leg may lead the agent to, or None for any.

    Under the opt-in no_known_exit modes only the stages in its map (C4,
    #610); a replayed exit is followed regardless.
    """
    if cmap is None or wait_info.get("replayed_exit") is not None:
        return None
    if _no_known_exit(wait_info) == DEFAULT_NO_KNOWN_EXIT:
        return None
    return cmap.known_nodes.__contains__


def _spawn_position(graph: "StageGraph", node_id: str) -> tuple[float, float] | None:
    """Where an agent standing on *node_id* is, for position-aware costs."""
    node = graph.nodes.get(node_id)
    if node is None:
        return None
    return (node.centroid_x, node.centroid_y)


def _assign_initial_exit(
    agent_id: int,
    wait_info: dict,
    graph: "StageGraph",
    cost_config,
    vis_model,
    time_s: float,
    seed: int,
    cognitive_maps: dict[int, AgentCognitiveMap],
    extinction_sampler,
    fed_rate_sampler=None,
    cached_segments: dict | None = None,
    required_exit: str | None = None,
    *,
    spawn_key: SpawnKey,
    agent_position: tuple[float, float] | None = None,
    rival_graph: "StageGraph | None" = None,
    anchor_config: RerouteConfig | None = None,
    route_history: list | None = None,
    keep_allocated: bool = False,
) -> str | None:
    """Point a freshly spawned agent at the best exit *it knows about*.

    The agent arrives holding a target picked by geometry alone -- the exit
    nearest its spawn point, chosen before it had a cognitive map. That is the
    wrong question: an agent who only knows the front door should walk to the
    front door however far it is. So the map is built first, then the exits are
    ranked on the subgraph the agent actually knows, by the same composite cost
    the reroute pass uses, and the cheapest one wins.

    Distances are measured from *agent_position*, where the agent stands, as
    the reroute pass measures them. Without it they run from the spawn area's
    node, which gives every agent of one spawn area the same exit (#350).

    ``exit_counts`` is deliberately not passed. Ranking against a tally that the
    very same loop is filling would let the queue term punish an exit for the
    agents already assigned to it, scattering a crowd that -- by hypothesis --
    all knows the same door. Congestion is a running condition, so it enters on
    reroute, not at t=0.

    With *required_exit* (exit replay) the agent takes the best ranked route to
    that exit, or the shortest graph path to it when the exit is outside the
    agent's map. Raises ExitReplayError when the exit cannot be reached.

    The exit the agent's journey ends at (``allocated_exit``) is a preference:
    routes are ranked with it as the current exit. The agent keeps it unless
    the exit-switch anchor of *anchor_config* (the cost model's by default)
    lets a rival replace it. With *keep_allocated* no cost replaces it, only
    its absence from the ranking (closed or not in the agent's map). When a
    rival replaces it, an ``allocation_preference`` row is appended to
    *route_history*. A replayed exit is followed as it is.

    With *rival_graph* routes are ranked on that graph instead of *graph*;
    the cognitive map is still made from *graph*.

    Returns the exit the agent is now heading for, or None when it knows no
    reachable exit, in which case the geometric assignment is left in place.
    """
    spawn_node = wait_info.get("current_origin") or wait_info.get(
        "current_target_stage"
    )
    if spawn_node is None or spawn_node not in graph.nodes:
        return None

    cmap = cognitive_maps.get(agent_id)
    if cmap is None:
        cmap = init_cognitive_map(
            spawn_node,
            graph,
            wait_info.get("familiarity", "full"),
            vis_model,
            time_s,
            # Same stream as the reroute pass, so an agent that reaches the
            # reroute loop first is given the identical map either way.
            rng=agent_rng(seed, spawn_key, PURPOSE_FAMILIARITY),
            entrance=wait_info.get("entrance"),
        )
        cognitive_maps[agent_id] = cmap

    rank_graph = graph if rival_graph is None else rival_graph
    allocated = wait_info.get("allocated_exit")
    # An agent of a free spawn area has ``only_exits`` and no exit to hold.
    if allocated is None and rival_graph is not None and "only_exits" not in wait_info:
        allocated = terminal_exit(wait_info, graph.nodes)
    ranked = rank_routes(
        rank_graph,
        spawn_node,
        time_s,
        0.0,
        extinction_sampler,
        fed_rate_sampler,
        cost_config,
        cached_segments=cached_segments,
        cognitive_map=cmap,
        agent_position=agent_position,
        current_exit=allocated,
    )
    if required_exit is not None:
        path = _replayed_path(rank_graph, spawn_node, ranked, required_exit)
        if path is None:
            raise ExitReplayError(
                f"Replayed exit {required_exit!r} of agent {agent_id} is not "
                f"reachable from {spawn_node!r}."
            )
        return required_exit if _apply_initial_path(wait_info, path) else None
    candidates = [rc for rc in ranked if not rc.rejected] or ranked
    if not candidates:
        return None

    best = candidates[0]
    if allocated is not None:
        config = anchor_config or RerouteConfig(cost_config=cost_config)
        best = _hold_allocation(best, ranked, allocated, config, keep_allocated)
    if not _apply_initial_path(wait_info, list(best.path)):
        return None
    if (
        allocated is not None
        and best.exit_id != allocated
        and route_history is not None
    ):
        held = next((rc for rc in ranked if rc.exit_id == allocated), None)
        route_history.append(_allocation_row(time_s, agent_id, allocated, held, best))
    return best.exit_id


def _hold_allocation(
    best, ranked: list, allocated: str, config: RerouteConfig, keep: bool = False
):
    """The route an agent allocated to *allocated* takes, given the *best* ranked.

    Rank 1 alone cannot say: in clear air every optical depth is zero, so a
    rival a hair cheaper would rank first. The allocated route stays unless
    the exit-switch anchor lets *best* replace it; it is also dropped when it
    is not ranked at all (its exit is closed or out of the agent's map). With
    *keep* only the latter applies.
    """
    if best.exit_id == allocated:
        return best
    held = next((rc for rc in ranked if rc.exit_id == allocated), None)
    if held is None:
        return best
    if not keep and _anchor_allows(best, held, config):
        return best
    return held


def _flow_origin(flow_dist: dict, source_id: int) -> str:
    """Return the replay origin of a flow source: its distribution key."""
    return f"flow:{flow_dist.get('dist_key') or source_id}"


def _check_flow_variants(flow_distributions: list, stage_map: dict) -> None:
    """Raise ValueError when a flow journey variant has no valid entry stage.

    A flow spawn draws its variant once, from its spawn key, so a variant that
    cannot be entered would be drawn again at every attempt and stall the
    source for the rest of the run.
    """
    for flow_dist in flow_distributions:
        for variant_info in flow_dist.get("journey_info") or []:
            _check_entry_stage(variant_info["variant_data"], stage_map, flow_dist)


def _check_entry_stage(variant: dict, stage_map: dict, flow_dist: dict) -> None:
    """Raise ValueError when a drawable *variant* has no valid entry stage.

    Zero-weight variants are skipped, although the picker can still return
    one on a draw of exactly 0.0 or through its first-variant fallback; both
    are negligible and rejecting such configs would break valid decks.
    """
    if float(variant.get("percentage", 0.0)) <= 0:
        return
    if any(stage_map.get(stage, -1) != -1 for stage in variant.get("entry_stages", [])):
        return
    name = variant.get("variant_name", variant.get("id"))
    raise ValueError(
        f"Flow distribution {flow_dist.get('dist_key')!r}: journey variant "
        f"{name!r} has no valid entry stage."
    )


class ExitReplayError(ValueError):
    """An agent cannot be given the exit it took in the replayed run."""


def _replayed_path(
    graph: "StageGraph", spawn_node: str, ranked: list, exit_id: str
) -> list[str] | None:
    """Return the route to *exit_id*: the best ranked one, else the shortest."""
    ordered = [rc for rc in ranked if not rc.rejected] + [
        rc for rc in ranked if rc.rejected
    ]
    for rc in ordered:
        if rc.exit_id == exit_id:
            return list(rc.path)
    found = graph.shortest_path_to(spawn_node, exit_id)
    return None if found is None else found[1]


def _apply_initial_path(wait_info: dict, path: list[str]) -> bool:
    """Point *wait_info* along *path*; return whether it was applied."""
    # Clear the geometric target so reroute_agent anchors on the spawn node and
    # writes the whole path, rather than treating the old exit as a waypoint.
    previous_stage = wait_info.get("current_target_stage")
    wait_info["current_target_stage"] = None
    reroute_agent(wait_info, path, wait_info.get("stage_configs", {}))
    if wait_info.get("current_target_stage") is None:
        # Nothing was applied, so ``target`` still points into the geometric
        # exit's polygon; keep that assignment whole rather than half-updating.
        wait_info["current_target_stage"] = previous_stage
        return False
    return True


# INITIAL_ORIGIN, SpawnKey and the key counter live in agent_seed, which
# simulation_init shares; the counter keeps its name here.
_spawn_key = assign_spawn_key


def _replayed_exit(
    replay_exits: Mapping[SpawnKey, str] | None, key: SpawnKey, agent_id: int
) -> str | None:
    """Return the exit the agent spawned at *key* took, or None.

    Raises ExitReplayError when replay is on and the key has no recorded exit.
    """
    if replay_exits is None:
        return None
    exit_id = replay_exits.get(key)
    if exit_id is None:
        raise ExitReplayError(
            f"--replay-exits has no exit for origin {key[0]!r} spawn index "
            f"{key[1]} (agent {agent_id}); replay needs the same scenario and seed."
        )
    return exit_id


def _check_replayed_exit(
    required_exit: str | None, heading: str | None, agent_id: int
) -> None:
    """Raise ExitReplayError when a replayed agent is not heading for its exit."""
    if required_exit is None or heading == required_exit:
        return
    raise ExitReplayError(
        f"Agent {agent_id} could not be sent to its replayed exit "
        f"{required_exit!r}; it is heading for {heading!r}."
    )


def _warn_unused_replay(
    replay_exits: Mapping[SpawnKey, str] | None, spawn_keys: dict[int, SpawnKey]
) -> None:
    """Warn when the replayed run spawned agents this run did not."""
    if replay_exits is None:
        return
    unused = set(replay_exits).difference(spawn_keys.values())
    if unused:
        _logger.warning(
            "--replay-exits: %d agent(s) of the replayed run were never spawned "
            "here (first: origin %r spawn index %d).",
            len(unused),
            *min(unused),
        )


def _replay_digest(replay_exits: Mapping[SpawnKey, str]) -> str:
    """Return a sha256 of the replayed rows, independent of their order."""
    rows = sorted(f"{o}\t{i}\t{e}" for (o, i), e in replay_exits.items())
    return hashlib.sha256("\n".join(rows).encode("utf-8")).hexdigest()


def _check_run_modes(
    smoke_blind: bool,
    reroute_config,
    tenability_config,
    replay_exits: Mapping[SpawnKey, str] | None,
    stage_graph: "StageGraph | None",
    no_known_exit: Mapping[str, str] | None = None,
) -> None:
    """Reject a smoke-blind run that would let smoke act, or a bad replay.

    An opt-in ``no_known_exit`` mode acts at each re-evaluation, so a run
    without a reroute pass (smoke-blind, or rerouting off) is rejected (D33).
    """
    if smoke_blind and reroute_config is not None:
        raise ValueError("smoke_blind runs take no reroute_config")
    if smoke_blind and tenability_config is not None:
        raise ValueError("smoke_blind runs take no tenability_config")
    _check_no_known_exit_modes(no_known_exit or {}, reroute_config, smoke_blind)
    if replay_exits is None:
        return
    if stage_graph is None:
        raise ValueError("--replay-exits needs a scenario with exit stages")
    unknown = sorted(set(replay_exits.values()) - set(stage_graph.exit_nodes()))
    if unknown:
        raise ValueError(
            f"--replay-exits names exits this scenario lacks: {', '.join(unknown)}"
        )


def _check_no_known_exit_modes(
    modes: Mapping[str, str], reroute_config, smoke_blind: bool
) -> None:
    """D33: an opt-in no_known_exit mode needs a reroute pass."""
    if reroute_config is not None:
        return
    for dist_id, mode in modes.items():
        if mode != DEFAULT_NO_KNOWN_EXIT:
            raise ValueError(
                messages.no_known_exit_needs_rerouting(dist_id, mode, smoke_blind)
            )


def _has_exit_schedule(stage_graph: "StageGraph | None") -> bool:
    """Whether any exit of *stage_graph* opens or closes on a schedule."""
    if stage_graph is None:
        return False
    return any(
        node.open_from_s is not None or node.closed_after_s is not None
        for node in stage_graph.nodes.values()
    )


def _last_exit_opening_s(stage_graph: "StageGraph | None") -> float:
    """The latest ``open_from_s`` of any exit of *stage_graph*, 0 if none."""
    if stage_graph is None:
        return 0.0
    return max(
        (
            node.open_from_s
            for node in stage_graph.nodes.values()
            if node.open_from_s is not None
        ),
        default=0.0,
    )


def _check_exit_schedule(has_schedule: bool, replay_exits) -> None:
    """Reject a scheduled exit in a run that replays its exits."""
    if has_schedule and replay_exits is not None:
        raise ValueError(
            "--replay-exits cannot be combined with exits that have "
            "open_from_s or closed_after_s: a replayed exit may be closed"
        )


def _check_path_agent(has_schedule: bool, wait_info: dict | None, agent_id) -> None:
    """Reject an agent the closure of an exit cannot hold back."""
    if has_schedule and (wait_info is None or wait_info.get("mode") != "path"):
        raise ValueError(
            f"Agent {agent_id} walks a JuPedSim journey, which leaves through "
            "an exit whether or not it is open; exits with open_from_s or "
            "closed_after_s need every agent on a routed path"
        )


def _heads_for_closed_exit(
    wait_info: dict, stage_graph: "StageGraph", time_s: float
) -> bool:
    """Whether the agent's path ends at an exit closed at *time_s*."""
    exit_id = _extract_terminal_exit(wait_info, stage_graph.nodes)
    return exit_id is not None and not stage_graph.nodes[exit_id].is_open(time_s)


def _usable_weight(entry: dict) -> float | None:
    """The weight of a ``journey_weights`` entry, or None when it places no one."""
    try:
        weight = float(entry.get("weight", 0.0))
    except (TypeError, ValueError):
        return None
    if not math.isfinite(weight) or weight <= 0.0:
        return None
    return weight


def _legacy_journey(dist_id, entry, sequences, allocations, loops, used_ids):
    """The internal journey for one ``journey_weights`` entry of *dist_id*, or None."""
    jid = entry.get("journey_id")
    sequence = sequences.get(jid)
    weight = _usable_weight(entry)
    if not sequence or weight is None:
        return None
    legacy_id = jid if jid not in used_ids else f"{jid}::{dist_id}"
    base_id, repeat = legacy_id, 0
    while legacy_id in used_ids:
        repeat += 1
        legacy_id = f"{base_id}::{repeat}"
    used_ids.add(legacy_id)
    stages = [dist_id, *sequence]
    pairs = list(zip(stages, stages[1:]))
    if loops.get(jid):
        pairs.append((stages[-1], stages[1]))
    transitions = [{"from": a, "to": b, "journey_id": legacy_id} for a, b in pairs]
    legacy = {
        "id": legacy_id,
        "stages": stages,
        "transitions": transitions,
        "spawn_weight": weight,
    }
    if jid in allocations:
        legacy["allocation"] = allocations[jid]
    return legacy


def _check_journey_weights(data: dict[str, Any]) -> None:
    """Raise when a start area's journey cannot be walked as written.

    An agent looks up its next stage by the stage it stands on, so a stage
    may occur once per sequence. Entries the loader skips anyway (no usable
    weight, a journey with an empty sequence) are not checked, and neither
    is a deck with old ``journeys``, which the loader reads instead.
    """
    if data.get("journeys"):
        return
    journeys = {
        j["id"]: j.get("sequence")
        for j in data.get("journeys_v2") or []
        if isinstance(j, dict) and j.get("id")
    }
    checkpoints = data.get("checkpoints") or data.get("waiting_polygons") or {}
    exits = data.get("exits") or {}
    used = [
        (dist_id, entry.get("journey_id"))
        for dist_id, dist in (data.get("distributions") or {}).items()
        for entry in dist.get("journey_weights") or []
        if _usable_weight(entry) is not None
    ]
    for dist_id, jid in used:
        if jid not in journeys:
            raise ValueError(
                f"Start area {dist_id!r}: journey_weights names the journey "
                f"{jid!r}, which journeys_v2 does not define."
            )
        _check_sequence(jid, journeys[jid] or [], checkpoints, exits)


def _check_sequence(jid: str, sequence: list[str], checkpoints, exits) -> None:
    unknown = [s for s in sequence if s not in checkpoints and s not in exits]
    if unknown:
        raise ValueError(
            f"Journey {jid!r} names {', '.join(map(repr, unknown))}, which is "
            "neither a checkpoint nor an exit of the scenario."
        )
    early = [stage for stage in sequence[:-1] if stage in exits]
    if early:
        raise ValueError(
            f"Journey {jid!r} goes on after the exit {early[0]!r}, where its "
            "agents leave. End the sequence at its first exit."
        )
    repeated = [stage for stage, n in Counter(sequence).items() if n > 1]
    if repeated:
        raise ValueError(
            f"Journey {jid!r} visits {', '.join(map(repr, repeated))} more than "
            "once, so the stage after it is ambiguous. Give the later visit its "
            "own checkpoint with the same coordinates and another id."
        )


def _migrate_journeys_v2(data: dict[str, Any]) -> None:
    """Backfill legacy ``journeys``/``transitions`` from the editor's ``journeys_v2``.

    The web UI saves routes as ``journeys_v2`` (id/name/color/sequence) with
    per-distribution ``journey_weights``, but the simulation loader only
    understands the legacy ``journeys`` (stages/transitions) shape — without
    this, scenarios saved from the editor have no ``journeys``/``transitions``,
    ``initialize_simulation_from_json`` decides the config needs fallback
    auto-routing, and the drawn route is silently never used.

    Every ``journey_weights`` entry of a distribution becomes one legacy
    journey whose ``spawn_weight`` is the share of that journey at spawn.
    ``"loop": true`` on a journey closes its sequence with a transition from
    the last stage back to the first. A weight that is not a number or is
    zero or less is skipped.
    """
    journeys_v2 = data.get("journeys_v2")
    if data.get("journeys") or not journeys_v2:
        return
    if not isinstance(journeys_v2, list):
        return

    sequences = {
        j["id"]: j["sequence"]
        for j in journeys_v2
        if isinstance(j, dict) and j.get("id") and j.get("sequence")
    }
    if not sequences:
        return

    allocations = {
        j["id"]: j["allocation"]
        for j in journeys_v2
        if isinstance(j, dict) and j.get("id") and "allocation" in j
    }

    loops = {
        j["id"]: j.get("loop") is True
        for j in journeys_v2
        if isinstance(j, dict) and j.get("id")
    }

    used_ids: set = set()
    legacy_journeys = []
    legacy_transitions = []
    for dist_id, dist in data.get("distributions", {}).items():
        for entry in dist.get("journey_weights") or []:
            legacy = _legacy_journey(
                dist_id, entry, sequences, allocations, loops, used_ids
            )
            if legacy is None:
                continue
            legacy_journeys.append(legacy)
            legacy_transitions.extend(legacy["transitions"])

    if legacy_journeys:
        data["journeys"] = legacy_journeys
        data["transitions"] = legacy_transitions


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def load_scenario(path: str) -> Scenario:
    """Load a scenario from a directory, ZIP bundle, or JSON file."""
    import zipfile

    resolved = pathlib.Path(path).resolve()

    if resolved.is_dir():
        preferred_json = resolved / "config.json"
        preferred_wkt = resolved / "geometry.wkt"
        json_files = (
            [preferred_json]
            if preferred_json.exists()
            else sorted(resolved.glob("*.json"))
        )
        wkt_files = (
            [preferred_wkt]
            if preferred_wkt.exists()
            else sorted(resolved.glob("*.wkt"))
        )
        if not json_files or not wkt_files:
            raise ValueError(
                f"Scenario directory must contain one JSON and one WKT file: {resolved}"
            )
        data = json.loads(json_files[0].read_text(encoding="utf-8"))
        walkable_wkt = wkt_files[0].read_text(encoding="utf-8").strip()
        source_path = str(resolved)
    elif resolved.suffix.lower() == ".json":
        data = json.loads(resolved.read_text(encoding="utf-8"))
        walkable_wkt = data.get("walkable_area_wkt") or data.get("geometry", {}).get(
            "walkable_area_wkt"
        )
        if not walkable_wkt:
            sibling_wkts = sorted(resolved.parent.glob("*.wkt"))
            if sibling_wkts:
                walkable_wkt = sibling_wkts[0].read_text(encoding="utf-8").strip()
        if not walkable_wkt:
            raise ValueError(
                "Scenario JSON must define walkable_area_wkt or live next to a .wkt file."
            )
        source_path = str(resolved)
    else:
        source_path = str(resolved)
        with zipfile.ZipFile(source_path) as zf:
            names = zf.namelist()

            json_name = next((n for n in names if n.endswith(".json")), None)
            if json_name is None:
                raise ValueError(f"ZIP contains no JSON file. Found: {names}")
            data = json.loads(zf.read(json_name))

            wkt_name = next((n for n in names if n.endswith(".wkt")), None)
            if wkt_name is None:
                raise ValueError(f"ZIP contains no WKT file. Found: {names}")
            walkable_wkt = zf.read(wkt_name).decode("utf-8").strip()

    _check_journey_weights(data)
    _migrate_journeys_v2(data)
    from .simulation_init import check_journey_transitions

    check_journey_transitions(data)
    preference_nodes(data)
    free_nodes(data)
    check_distribution_values(data)
    warn_unknown_parameter_keys(data)
    warn_unknown_scenario_keys(data)
    warn_unknown_routing_keys(data.get("routing"))

    sim_settings = data.get("config", {}).get("simulation_settings", {})
    sim_params = sim_settings.get("simulationParams", {})
    model_type = sim_params.get("model_type", "CollisionFreeSpeedModel")
    seed = sim_settings.get("baseSeed", 42)

    sim_params.setdefault("max_simulation_time", 300)

    return Scenario(
        raw=data,
        walkable_area_wkt=walkable_wkt,
        model_type=model_type,
        seed=seed,
        sim_params=sim_params,
        source_path=source_path,
    )


def _recorded_free_speed(
    agent_speed_state: dict[int, dict[str, Any]], agent_id: int
) -> float | None:
    """Return the agent's speed recorded before any zone or FIC slowdown.

    A flow agent can be slowed by a zone or by FIC before its first smoke
    update, so its current speed is not its free speed.
    """
    original = agent_speed_state.get(agent_id, {}).get("original_speed")
    if original is None or float(original) <= 0.0:
        return None
    return float(original)


def _report_heat_humidity(fed_history) -> dict[str, Any]:
    """Summarise the endpoint humidity check of the FED history; warn if humid."""
    summary = heat_humidity_summary(fed_history)
    if summary["humid_rows"]:
        _logger.warning(
            "Water vapour at or above 10 %% by volume: %d sample(s), %d "
            "agent(s), maximum fraction %.3f. The --heat-endpoint laws hold "
            "for air with less than 10 %% water vapour (SFPE Ch. 63, p. 2383) "
            "and overestimate the tolerance time in humid air; the dose is "
            "unchanged (heat_humidity = humid in the FED history).",
            summary["humid_rows"],
            summary["humid_agents"],
            summary["max_water_vapour_fraction"],
        )
    return summary


def _report_outside(
    smoke_history, fed_history, smoke_speed_model, fed_model, heat_fed_model
) -> dict[str, Any]:
    """Count the history rows sampled outside the FDS domain; log a summary.

    The smoke history counts when it is recorded, the FED history otherwise;
    each row stands for one update interval of its model.
    """
    rows, model = smoke_history, smoke_speed_model
    if not any("in_fds_domain" in r for r in rows[:1]):
        rows, model = fed_history, fed_model or heat_fed_model
    interval = float(getattr(getattr(model, "config", None), "update_interval_s", 0))
    counts = count_outside(rows, interval)
    if counts["rows"]:
        _logger.warning(
            "Outside the FDS domain: %d agent(s), %d sample(s), about %.1f "
            "agent-seconds read ambient air and clear sight there "
            "(in_fds_domain = False in the smoke and FED histories).",
            counts["agents"],
            counts["rows"],
            counts["agent_seconds"],
        )
    return counts


def run_scenario(
    scenario: Scenario,
    *,
    seed: int | None = None,
    smoke_speed_model: "SmokeSpeedModel | None" = None,
    fed_model: "DefaultFedModel | None" = None,
    heat_fed_model: "DefaultHeatFedModel | None" = None,
    tenability_config: "TenabilityConfig | None" = None,
    reroute_config: RerouteConfig | None = None,
    collect_route_cost_history: bool = False,
    collect_cognitive_map_history: bool = False,
    vis_model: "VisibilityModel | None" = None,
    progress_callback: ProgressCallback | None = None,
    smoke_blind: bool = False,
    replay_exits: Mapping[SpawnKey, str] | None = None,
    require_fds_coverage: bool = False,
    frame_recorder: "FrameRecorder | None" = None,
) -> ScenarioResult:
    """Run a scenario with the same shared setup/runtime semantics as the web app.

    When ``progress_callback`` is supplied it receives a :class:`ProgressEvent`
    at the same throttled cadence as the stdout progress line. The default
    ``None`` leaves runtime behavior unchanged.

    ``smoke_blind`` samples the smoke and FED models for the histories only:
    agents walk and choose exits as in clear air. It takes no
    ``reroute_config`` and no ``tenability_config``. ``replay_exits`` maps
    ``(origin, spawn_index)`` to the exit the agent spawned there took in an
    earlier run (see ``ScenarioResult.exit_history``); each path agent is sent
    there by the route clear-air costs rank best on its map.

    Before the first step the walkable area, exits, checkpoints, spawn areas,
    signs and route edges are checked against the FDS slice coverage, and
    whatever lies outside is logged (see ``fds_coverage``). With
    ``require_fds_coverage`` it is an error instead; the fields and the
    visibility model must then be built with the same flag so that a sample
    outside also raises. Smoke and FED history rows carry ``in_fds_domain``.

    ``frame_recorder`` (a :class:`~pyfds_evac.core.plan_view.FrameRecorder`)
    is called after every step to send plan-view frames; it only reads, so
    the results are the same without it.

    A ``reroute_config`` without a ``cost_config`` takes its route costs
    from the scenario's ``routing`` block, read when the run starts, for
    the first exit choice, the closure re-choice and rerouting; an
    explicit ``cost_config`` overrides the block.
    """
    _require_jupedsim()
    from .simulation_init import (
        _crowds_agents,
        _find_nearest_exit,
        _jupedsim_positions,
        _occupied,
        _random_point_in_polygon,
        _refuses_position,
        build_agent_path_state,
        create_agent_parameters,
        initialize_simulation_from_json,
    )

    # An explicit cost config bypasses from_routing_params, so a removed
    # routing key is checked here whatever the overrides (#187).
    check_removed_routing_keys(scenario.raw.get("routing"))
    # set_agent_params checks only some values; a deck edited through the API
    # is checked here as a loaded one is (#1033).
    check_distribution_values(scenario.raw)
    seed = seed if seed is not None else scenario.seed
    if seed_out_of_range(seed):
        raise ValueError(messages.seed_out_of_range(seed))
    if reroute_config is not None and reroute_config.cost_config is None:
        reroute_config = replace(
            reroute_config,
            cost_config=RouteCostConfig.from_routing_params(
                scenario.raw.get("routing")
            ),
        )

    dt = checked_dt(scenario.sim_params)
    step_warning = large_step_warning(scenario.model_type, dt)
    if step_warning is not None:
        _logger.warning(step_warning)
    reach_warning = exit_reach_warning(
        scenario.model_type, scenario.walkable_polygon, scenario.raw
    )
    if reach_warning is not None:
        _logger.warning(reach_warning)
    model = _build_model(scenario.model_type, scenario.sim_params, seed)

    sqlite_tmp = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
    output_file = sqlite_tmp.name
    writer = None
    config_tmp = None
    # Set once the result is built; until then a raise removes the run's
    # temporary trajectory and manifest (#331).
    result_built = False
    try:
        sqlite_tmp.close()

        writer = jps.SqliteTrajectoryWriter(
            output_file=pathlib.Path(output_file),
            every_nth_frame=output_stride(dt),
        )
        simulation = jps.Simulation(
            model=model,
            geometry=scenario.walkable_polygon,
            trajectory_writer=writer,
            dt=dt,
        )
        step_s = simulation.delta_time()

        config_tmp = tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False)
        json.dump(scenario.raw, config_tmp, indent=2)
        config_tmp.close()

        walkable_area = SimpleNamespace(polygon=scenario.walkable_polygon)
        global_parameters = SimpleNamespace(**scenario.sim_params)
        _, _positions, agent_radii, spawning_info = initialize_simulation_from_json(
            config_tmp.name,
            simulation,
            walkable_area,
            seed=seed,
            model_type=scenario.model_type,
            global_parameters=global_parameters,
        )

        initial_agent_count = simulation.agent_count()
        has_flow_spawning = spawning_info.get("has_flow_spawning", False)
        spawning_freqs_and_numbers = spawning_info.get("spawning_freqs_and_numbers", [])
        starting_pos_per_source = spawning_info.get("starting_pos_per_source", [])
        num_agents_per_source = spawning_info.get("num_agents_per_source", [])
        agent_counter_per_source = spawning_info.get("agent_counter_per_source", [])
        flow_distributions = spawning_info.get("flow_distributions", [])
        has_premovement = spawning_info.get("has_premovement", False)
        premovement_times = spawning_info.get("premovement_times", {})
        direct_steering_info = spawning_info.get("direct_steering_info", {})
        agent_wait_info = spawning_info.get("agent_wait_info", {})
        checkpoint_throughput_tracker = {}
        agent_speed_state: dict[int, dict[str, Any]] = {}
        smoke_speed_state: dict[int, float] = {}
        smoke_takes_free_speed = smoke_speed_model is not None and (
            sample_accepts_free_speed(smoke_speed_model.sample)
        )
        smoke_history: list[dict[str, Any]] = []
        fed_state: dict[int, dict[str, float]] = {}
        heat_fed_state: dict[int, dict[str, float]] = {}
        # Set only with --heat-endpoint; default rows keep their columns.
        heat_endpoint = getattr(heat_fed_model, "endpoint", None)
        fed_history: list[dict[str, Any]] = []
        incapacitated_agents: set[int] = set()
        # Agents JuPedSim listed as removed in the last step: they have
        # left and cannot be incapacitated any more.
        leaving_agents: set[int] = set()
        last_exit_time: float | None = None
        exit_times: dict[int, float] = {}
        marked_for_removal: set[int] = set()
        fed_irritant_columns = tuple(
            getattr(getattr(fed_model, "field", None), "sampled_irritants", ())
        )
        # Set when only incapacitated agents are left inside.
        stopped_all_mobile_left = False
        # Which track (gas / heat / both) tripped incapacitation for each
        # agent -- the two doses are independent (see fed.py's
        # TenabilityConfig docstring), so "why" isn't recoverable from
        # fed_cumulative/heat_fed_cumulative alone once both are being
        # tracked.
        incapacitated_cause: dict[int, str] = {}
        # Per-agent incapacitation threshold (population variability). Sampled
        # lazily on first FED evaluation from the agent's own seeded stream, so
        # the draw does not depend on the order agents are first evaluated in;
        # deterministic mode reuses fed_threshold for all.
        incap_thresholds: dict[int, float] = {}
        # Independent stream for the heat track -- not the same dose as gas
        # FED, so its threshold draws must not be correlated with the gas ones.
        incap_heat_thresholds: dict[int, float] = {}

        def _incap_threshold(aid: int) -> float:
            t = incap_thresholds.get(aid)
            if t is None:
                if tenability_config is None:
                    t = float("inf")
                else:
                    rng = agent_rng(
                        seed, lookup_spawn_key(spawn_keys, aid), PURPOSE_INCAP_GAS
                    )
                    t = sample_incapacitation_threshold(tenability_config, rng)
                incap_thresholds[aid] = t
            return t

        def _incap_heat_threshold(aid: int) -> float:
            t = incap_heat_thresholds.get(aid)
            if t is None:
                if tenability_config is None:
                    t = float("inf")
                else:
                    rng = agent_rng(
                        seed, lookup_spawn_key(spawn_keys, aid), PURPOSE_INCAP_HEAT
                    )
                    t = sample_heat_incapacitation_threshold(tenability_config, rng)
                incap_heat_thresholds[aid] = t
            return t

        last_smoke_update_time = None
        last_fed_update_time = None
        last_reroute_check_time: float | None = None
        # The reroute pass runs at the configured interval, at most once per
        # REROUTE_CHECK_PERIOD_S; the closure-only pass has no interval (#660).
        reroute_pass_period_s = (
            REROUTE_CHECK_PERIOD_S
            if reroute_config is None
            else min(REROUTE_CHECK_PERIOD_S, reroute_config.reevaluation_interval_s)
        )
        route_history: list[dict[str, Any]] = []
        # Exit each path agent is heading for, then the one it left through.
        agent_exits: dict[int, str] = {}
        # Run-local spawn order of every agent per origin, assigned where it
        # is added; JuPedSim ids can skip (#198). Per-agent draws are seeded
        # from it, and the JuPedSim id stays the lookup key.
        spawn_keys: dict[int, SpawnKey] = dict(spawning_info.get("spawn_keys", {}))
        origin_counts: dict[str, int] = dict(spawning_info.get("origin_counts", {}))
        route_cost_history: list[dict[str, Any]] = []
        agent_route_state: dict[int, AgentRouteState] = {}
        cognitive_maps: dict[int, AgentCognitiveMap] = {}
        cognitive_map_history: list[dict[str, Any]] = []
        # Rows of the maps of agents already gone; the rest join at the end.
        knowledge_history: list[dict[str, Any]] = []
        # Size of each agent's map when it was last recorded, so a later frame
        # can be compared against the previous one and only changes recorded.
        _cmap_seen: dict[int, tuple[int, int]] = {}
        route_segment_cache: dict[tuple[str, str], Any] | None = None
        stage_graph: StageGraph | None = None
        # The graph on which agents of a preference node are ranked: the stage
        # graph plus the rival exits their spawn area sees. Only ranking reads
        # it; the cognitive map and every other use stay on the stage graph.
        rival_graph: StageGraph | None = None
        rival_sources = preference_nodes(scenario.raw)
        # Agents of a hard spawn area are ranked on a graph per allocated exit
        # that leads to that exit only, those of a free one on a graph with the
        # exits drawn for it.
        hard_sources = hard_nodes(scenario.raw)
        free_sources = free_nodes(scenario.raw)
        only_exits_graphs: dict[frozenset[str], StageGraph] = {}
        distribution_stage_configs: dict[str, dict[str, Any]] = {}
        reroute_debug_printed = False
        reroute_debug_samples = 0
        _fed_rate_adapter = None
        _fed_rate_memo = _fed_rate_memo_flag(scenario.raw.get("routing"))
        # The graph is built whenever there are stages to walk between, not only
        # when rerouting is on: the initial exit choice is ranked on it too, and
        # that choice is made in every run.
        if direct_steering_info:
            stage_graph = StageGraph.from_scenario(
                direct_steering_info,
                scenario.raw.get("transitions", []),
                distributions=scenario.raw.get("distributions"),
                walkable_polygon=scenario.walkable_polygon,
            )
            route_segment_cache = {}
            if rival_sources:
                rival_graph = with_rival_edges(stage_graph, sorted(rival_sources))
            # Spawn areas as steerable patrol stops. Stage configs are built
            # from direct_steering_info, which holds crossings and exits only,
            # so a wandering agent could never be routed back to its own
            # spawn area -- and an agent that knows nothing but its spawn and
            # the checkpoint it stands on would have no patrol at all.
            for _dist_id, _dist in (scenario.raw.get("distributions") or {}).items():
                _coords = _dist.get("coordinates")
                if _dist_id in stage_graph.nodes and _coords and len(_coords) >= 3:
                    distribution_stage_configs[_dist_id] = {
                        "polygon": Polygon(_coords),
                        "stage_type": "distribution",
                        "waiting_time": 0.0,
                        "waiting_time_distribution": "constant",
                        "waiting_time_std": 1.0,
                        "enable_throughput_throttling": False,
                        "max_throughput": 1.0,
                        "speed_factor": 1.0,
                    }
            # Not every FED model can be sampled ahead of the agent -- the
            # constant-input ones only know the dose here and now -- and route
            # costs are the one caller that needs the spatial rate.
            _fed_rate_adapter = (
                _FedRateAdapter(fed_model, memo=_fed_rate_memo)
                if hasattr(fed_model, "sample_rate")
                else None
            )
            if reroute_config is not None:
                _logger.debug(
                    "Reroute debug: "
                    f"nodes={len(stage_graph.nodes)} "
                    f"edges={sum(len(edges) for edges in stage_graph.edges.values())} "
                    f"direct_steering={len(direct_steering_info)} "
                    f"wait_info={len(agent_wait_info)}"
                )
        no_known_exit_by_dist = distribution_no_known_exit(scenario.raw)
        distribution_entrances(scenario.raw)
        distribution_familiarities(scenario.raw)
        _check_run_modes(
            smoke_blind,
            reroute_config,
            tenability_config,
            replay_exits,
            stage_graph,
            no_known_exit_by_dist,
        )
        if stage_graph is not None:
            for dist_id in stranded_distributions(stage_graph, scenario.raw):
                _logger.warning(messages.unsigned_exits_only(dist_id))
            for found in unreachable_known_exits(stage_graph, scenario.raw):
                _logger.warning(messages.unreachable_known_exit(*found))
        has_exit_schedule = _has_exit_schedule(stage_graph)
        last_exit_opening_s = _last_exit_opening_s(stage_graph)
        _check_exit_schedule(has_exit_schedule, replay_exits)
        # Pre-compute familiarity per distribution index. The value may be
        # "full", "discovery", or a probability in [0, 1] that each exit is
        # already known -- a real crowd is a gradient, not two camps.
        dist_familiarity: list = [
            (parameters_as_dict(d.get("parameters")) or {}).get("familiarity", "full")
            for d in scenario.raw.get("distributions", {}).values()
        ]
        # The exit each spawn area's occupants walked in through, which they
        # know whatever their familiarity.
        dist_entrance: list = [
            (parameters_as_dict(d.get("parameters")) or {}).get("entrance")
            for d in scenario.raw.get("distributions", {}).values()
        ]
        dist_no_known_exit: list = list(no_known_exit_by_dist.values())
        # Weights for the opening choice. With rerouting on these are the same
        # weights the reroute pass uses, so turning rerouting off changes when
        # routes are re-ranked, not how they are scored.
        initial_cost_config = (
            _cost_config(reroute_config)
            if reroute_config is not None
            else RouteCostConfig.from_routing_params(scenario.raw.get("routing"))
        )

        def _ranking_graph(wait_info: dict) -> StageGraph | None:
            """The graph to rank on for this agent, or None for the stage graph.

            Rivals are visible from the spawn area of a preference node, which
            is the ranking source until the agent's origin moves on. An agent
            with a hard allocation sees its own exit only, and one of a free
            spawn area the exits drawn for that area, for the whole run.
            """
            only_exits = wait_info.get("only_exits")
            if only_exits is not None and stage_graph is not None:
                if only_exits not in only_exits_graphs:
                    only_exits_graphs[only_exits] = with_only_exits(
                        stage_graph, only_exits
                    )
                return only_exits_graphs[only_exits]
            if rival_graph is None:
                return None
            source = wait_info.get("current_origin") or wait_info.get(
                "current_target_stage"
            )
            return rival_graph if source in rival_sources else None

        def _initial_exit_choice(
            agent_id: int,
            wait_info: dict,
            cached_segments: dict | None = None,
            origin: str = INITIAL_ORIGIN,
        ) -> str | None:
            """Re-target one just-spawned agent onto the best exit it knows.

            *cached_segments* is only safe to share between agents ranked at the
            same instant, since segment costs depend on the smoke field at that
            time; flow-spawned agents therefore pass nothing, and their
            *origin*.
            """
            if stage_graph is None or wait_info.get("mode") != "path":
                return None
            key = lookup_spawn_key(spawn_keys, agent_id, origin)
            required_exit = _replayed_exit(replay_exits, key, agent_id)
            # A replayed or smoke-blind choice is made as in clear air.
            clear_air = smoke_blind or required_exit is not None
            spawn_time = simulation.elapsed_time()
            spawn_node = wait_info.get("current_origin")
            if spawn_node in free_sources:
                wait_info["allocated_exit"] = None
            if required_exit is None and spawn_node in free_sources:
                wait_info["only_exits"] = free_sources[spawn_node]
            hard_exit = wait_info.get("allocated_exit")
            if required_exit is None and hard_exit and spawn_node in hard_sources:
                wait_info["only_exits"] = frozenset({hard_exit})
            rival = _ranking_graph(wait_info)
            chosen = _assign_initial_exit(
                agent_id,
                wait_info,
                stage_graph,
                initial_cost_config,
                vis_model,
                spawn_time,
                seed,
                cognitive_maps,
                extinction_sampler=(
                    smoke_speed_model.field
                    if smoke_speed_model is not None and not clear_air
                    else _ZERO_EXTINCTION
                ),
                fed_rate_sampler=None if clear_air else _fed_rate_adapter,
                cached_segments=cached_segments,
                required_exit=required_exit,
                spawn_key=key,
                agent_position=extract_agent_xy(simulation.agent(agent_id)),
                rival_graph=rival,
                anchor_config=reroute_config,
                route_history=route_history,
                keep_allocated=reroute_config is None,
            )
            if required_exit is not None:
                # A replayed exit is followed whether or not it is known.
                wait_info["replayed_exit"] = required_exit
            scripted_exit = _extract_terminal_exit(wait_info, stage_graph.nodes)
            _check_replayed_exit(required_exit, scripted_exit, agent_id)
            # An agent that knows no exit heads for the scripted one only on
            # the default route; under the opt-in modes it has no exit (#610).
            if scripted_exit is not None and (
                chosen is not None or _no_known_exit(wait_info) == DEFAULT_NO_KNOWN_EXIT
            ):
                agent_exits[agent_id] = scripted_exit
            if chosen is not None and reroute_config is not None:
                # This *was* the agent's first route evaluation, so record it as
                # one. Otherwise the reroute pass fires its own first evaluation
                # in the same timestep, differing only in that it now sees an
                # exit_counts tally built from these very assignments -- and the
                # queue term promptly scatters a crowd that, by hypothesis, all
                # knows the same door. Congestion should redirect people once it
                # exists, not before anyone has taken a step.
                agent_route_state[agent_id] = AgentRouteState(
                    current_exit=chosen,
                    last_eval_time_s=spawn_time,
                    eval_offset_s=compute_eval_offset(
                        stagger_index(key),
                        reroute_config.reevaluation_interval_s,
                        step_s,
                    ),
                )
            return chosen

        smoke_domain_fields = domain_fields(smoke_speed_model)
        fed_domain_fields = domain_fields(fed_model, heat_fed_model)
        fds_coverage = check_fds_coverage(
            walkable=scenario.walkable_polygon,
            raw=scenario.raw,
            samplers=model_samplers(smoke_speed_model, fed_model, heat_fed_model),
            stage_graph=stage_graph,
            vis_model=vis_model,
        )
        apply_coverage_policy(fds_coverage, require_fds_coverage=require_fds_coverage)

        # Every agent placed at t=0 arrived holding a geometrically nearest exit.
        # Re-decide it now that the graph exists, before exit_counts is seeded
        # from those assignments -- seeding first would tally the exits nobody
        # actually chose.
        _initial_segment_cache: dict = {}
        for _agent_id_init, _wi in agent_wait_info.items():
            _initial_exit_choice(_agent_id_init, _wi, _initial_segment_cache)

        for _agent in simulation.agents():
            _agent_id = int(_agent.id)
            _check_path_agent(
                has_exit_schedule, agent_wait_info.get(_agent_id), _agent_id
            )

        exit_counts: dict[str, int] = {}
        _queue_state: dict[str, Any] = {}

        def _queue_index(current_time: float, graph: StageGraph) -> ExitQueueIndex:
            """The holders of each exit at *current_time*, from live positions."""
            if _queue_state.get("time") == current_time:
                cached: ExitQueueIndex = _queue_state["index"]
                return cached
            points = {
                node_id: (node.centroid_x, node.centroid_y)
                for node_id, node in graph.nodes.items()
                if node.stage_type == "exit"
            }
            holders = []
            for agent in simulation.agents():
                rs = agent_route_state.get(int(agent.id))
                x, y = extract_agent_xy(agent)
                if rs is None or rs.counted_exit is None or x is None or y is None:
                    continue
                holders.append((int(agent.id), rs.counted_exit, (x, y)))
            index = ExitQueueIndex(points)
            index.build(holders)
            _queue_state.update(time=current_time, index=index)
            return index

        def _agent_xy(agent_id: int) -> tuple[float, float]:
            x, y = extract_agent_xy(simulation.agent(agent_id))
            if x is None or y is None:
                raise ValueError(f"Exit queue: agent {agent_id} has no position")
            return x, y

        def _exit_queue_counts(
            agent_id: int,
            current_time: float,
            config: RerouteConfig,
            graph: StageGraph,
        ) -> dict[str, int]:
            """Per exit, the holders ahead of this agent; the global tally when w_queue is 0.

            The tally is inert at weight 0; it keeps the argument of the route
            functions the same for every weight.
            """
            if _cost_config(config).w_queue <= 0:
                return exit_counts
            index = _queue_index(current_time, graph)
            return index.ahead(agent_id, _agent_xy(agent_id))

        def _move_holder(agent_id: int, old: str | None, new: str | None) -> None:
            """Move one agent's holder entry between exits, in both tallies."""
            if old == new:
                return
            _move_count(exit_counts, old, new)
            if "index" in _queue_state:
                _queue_state["index"].move(agent_id, new, _agent_xy(agent_id))

        _engine_cache: list = []

        def _spawn_routing_engine():
            """The routing engine for walking distances at a flow spawn."""
            if not _engine_cache:
                _engine_cache.append(
                    stage_graph.routing_engine
                    if stage_graph is not None
                    and stage_graph.routing_engine is not None
                    else jps.RoutingEngine(scenario.walkable_polygon)
                )
            return _engine_cache[0]

        # Whether the exit each agent left through was in its map then (#610).
        exit_in_map: dict[int, bool] = {}

        def _knows(agent_id: int, exit_id: str | None) -> bool:
            """Whether *exit_id* is in the agent's map (no map: no limit)."""
            cmap = cognitive_maps.get(agent_id)
            return cmap is None or exit_id in cmap.known_nodes

        def _arrive(agent_id: int, wait_info: dict, x, y, time_s: float) -> None:
            """The agent reached its target stage: learn, then move on.

            The map grows before the next leg is drawn, so a stage seen from
            here counts as known when the leg toward it is checked.
            """
            cmap = cognitive_maps.get(agent_id)
            arrived = wait_info.get("current_target_stage")
            if wait_info.get("looked_node") not in (None, arrived):
                # A visit to another node: the next one may look again (#250).
                wait_info.pop("looked_node")
            if (
                cmap is not None
                and stage_graph is not None
                and arrived in stage_graph.nodes
            ):
                expand_on_arrival(
                    cmap,
                    arrived,
                    stage_graph,
                    vis_model=vis_model,
                    time_s=time_s,
                    ax=x,
                    ay=y,
                    from_node=wait_info.get("current_origin"),
                )
            advance_path_target(wait_info, may_enter=_may_enter(cmap, wait_info))

        # Looks before a patrol (#250): completed, and given up at the timeout.
        look_counts = {"looks": 0, "timeouts": 0}

        def _step_look(
            agent_id: int, agent, wait_info: dict, x, y, time_s: float
        ) -> None:
            """One step of the walk to a node point, ended once it is reached.

            The agent's visit to the node is complete already, so its waiting
            time, throughput limit and closure do not apply. It looks from
            where it stands and goes idle, and the reroute pass decides.
            """
            point = wait_info["look_point"]
            deadline = wait_info.get("look_deadline")
            if deadline is None:
                timeout = look_timeout_s(
                    math.hypot(x - point[0], y - point[1]),
                    ensure_agent_speed_state(agent_speed_state, agent_id, agent).get(
                        "original_speed"
                    ),
                )
                deadline = math.inf if timeout is None else time_s + timeout
                wait_info["look_deadline"] = deadline
            if reached_node_point(x, y, point, look_radius(wait_info)):
                look_counts["looks"] += 1
                node = wait_info.get("current_target_stage")
                cmap = cognitive_maps.get(agent_id)
                if cmap is not None and stage_graph is not None and node is not None:
                    expand_on_arrival(
                        cmap,
                        node,
                        stage_graph,
                        vis_model=vis_model,
                        time_s=time_s,
                        ax=x,
                        ay=y,
                        from_node=node,
                        how=LEARN_LOOK,
                    )
                end_look(wait_info)
                return
            if deadline is not None and time_s >= deadline:
                look_counts["timeouts"] += 1
                _logger.warning(
                    "Agent %s gave up walking to the node point of %s at "
                    "t=%.2f s, %.2f m short: it patrols from where it stands.",
                    agent_id,
                    wait_info.get("current_target_stage"),
                    time_s,
                    math.hypot(x - point[0], y - point[1]),
                )
                end_look(wait_info)

        def _seed_route_state(agent_id: int, wait_info: dict, key: SpawnKey) -> None:
            """Count a just-spawned path agent at its exit (rerouting on).

            An agent that chose a known exit is counted at it. One that knows
            none follows the default route under ``default_route`` and is
            counted at that exit, with a ``default_route`` row in the route
            history unless the exit has not opened yet (#743); under the
            opt-in modes it heads for no exit (#610).
            """
            if reroute_config is None or stage_graph is None:
                return
            if wait_info.get("mode") != "path":
                return
            exit_id = _extract_terminal_exit(wait_info, stage_graph.nodes)
            rs = agent_route_state.get(agent_id)
            if rs is not None:
                rs.current_exit = exit_id or rs.current_exit
            else:
                rs = AgentRouteState(
                    eval_offset_s=compute_eval_offset(
                        stagger_index(key),
                        reroute_config.reevaluation_interval_s,
                        step_s,
                    ),
                )
                agent_route_state[agent_id] = rs
                if (
                    exit_id is not None
                    and _no_known_exit(wait_info) == DEFAULT_NO_KNOWN_EXIT
                ):
                    rs.default_exit = exit_id
                    spawn_time = simulation.elapsed_time()
                    if not _opens_later(stage_graph, exit_id, spawn_time):
                        route_history.append(
                            _default_route_row(spawn_time, agent_id, exit_id)
                        )
            if rs.counted_exit is not None:
                exit_counts[rs.counted_exit] = exit_counts.get(rs.counted_exit, 0) + 1
                if "index" in _queue_state:
                    _queue_state["index"].move(
                        agent_id, rs.counted_exit, _agent_xy(agent_id)
                    )

        def _prepare_route_agent(
            agent_id: int, wait_info: dict, current_time: float, config: RerouteConfig
        ) -> AgentRouteState:
            """The route state of a path agent, created with its map on first use."""
            # Spawn areas become steerable patrol stops for wander.
            for _dist_id, _cfg in distribution_stage_configs.items():
                wait_info["stage_configs"].setdefault(_dist_id, _cfg)
            # A look ends with the node point under the agent's body (#250).
            wait_info.setdefault("body_radius", float(agent_radii.get(agent_id, 0.2)))
            # Initialize route state on first encounter.
            if agent_id not in agent_route_state:
                agent_route_state[agent_id] = AgentRouteState(
                    eval_offset_s=compute_eval_offset(
                        stagger_index(lookup_spawn_key(spawn_keys, agent_id)),
                        config.reevaluation_interval_s,
                        step_s,
                    ),
                )
            # Initialize cognitive map on first encounter.
            if agent_id not in cognitive_maps and stage_graph is not None:
                spawn_node = wait_info.get("current_origin") or wait_info.get(
                    "current_target_stage"
                )
                if spawn_node is not None:
                    familiarity = wait_info.get("familiarity", "full")
                    cognitive_maps[agent_id] = init_cognitive_map(
                        spawn_node,
                        stage_graph,
                        familiarity,
                        vis_model,
                        current_time,
                        # Seeded per agent so a probabilistic draw is
                        # reproducible under a fixed run seed.
                        rng=agent_rng(
                            seed,
                            lookup_spawn_key(spawn_keys, agent_id),
                            PURPOSE_FAMILIARITY,
                        ),
                        entrance=wait_info.get("entrance"),
                    )
            route_state = agent_route_state[agent_id]
            if route_state.known_at_last_eval is None:
                # What the agent knows before its first evaluation, so an
                # exit learned since is labelled learned_exit (#92).
                route_state.known_at_last_eval = _known_nodes(
                    cognitive_maps.get(agent_id)
                )
            return route_state

        def _reevaluate(
            agent_id: int,
            wait_info: dict,
            rs: AgentRouteState,
            current_time: float,
            extinction_sampler,
            route_segment_cache: dict,
            config: RerouteConfig,
            graph: StageGraph,
        ) -> None:
            """One route evaluation of a path agent, with its bookkeeping.

            The reroute pass and a flow spawn that knows no exit share it, so an
            agent decides the same way whenever it is evaluated (#610).
            """
            current_fed = fed_state.get(agent_id, {}).get("cumulative", 0.0)
            rank_graph = _ranking_graph(wait_info) or graph
            # Expand cognitive map from current position before reevaluation.
            _cmap = cognitive_maps.get(agent_id)
            _pos = wait_info.get("current_position")
            if _cmap is not None and graph is not None:
                _cur_node = wait_info.get("current_origin") or wait_info.get(
                    "current_target_stage"
                )
                if _cur_node is not None and _pos is not None:
                    expand_from_visibility(
                        _cmap,
                        _cur_node,
                        graph,
                        vis_model,
                        current_time,
                        _pos[0],
                        _pos[1],
                    )
            queue_counts = _exit_queue_counts(agent_id, current_time, config, graph)
            if collect_route_cost_history:
                source = wait_info.get("current_origin") or wait_info.get(
                    "current_target_stage"
                )
                if source is not None and source in graph.nodes:
                    ranked = rank_routes(
                        rank_graph,
                        source,
                        current_time,
                        current_fed,
                        extinction_sampler,
                        _fed_rate_adapter,
                        _cost_config(config),
                        cached_segments=route_segment_cache,
                        exit_counts=queue_counts,
                        cognitive_map=_cmap,
                        agent_position=tuple(_pos) if _pos is not None else None,
                        current_exit=rs.current_exit or None,
                        current_target=wait_info.get("current_target_stage"),
                        current_path=_active_path(wait_info),
                    )
                    for route_rank, rc in enumerate(ranked, start=1):
                        _exit_node = graph.nodes.get(rc.exit_id)
                        _exit_cap = (
                            _exit_node.capacity_agents_per_s
                            if _exit_node is not None
                            and _exit_node.capacity_agents_per_s is not None
                            else _cost_config(config).default_exit_capacity
                        )
                        route_cost_history.append(
                            {
                                "time_s": round(float(current_time), 6),
                                "agent_id": agent_id,
                                "source": source,
                                "current_exit": rs.current_exit or "",
                                "current_fed": float(current_fed),
                                "route_rank": route_rank,
                                "exit_id": rc.exit_id,
                                "path": " > ".join(rc.path),
                                "path_length_m": float(rc.path_length_m),
                                "k_ave_route": float(rc.k_ave_route),
                                "travel_time_s": float(rc.travel_time_s),
                                "fed_max_route": float(rc.fed_max_route),
                                "composite_cost": float(rc.composite_cost),
                                # The gate's own diagnostics. Without
                                # them its decisions cannot be audited
                                # from its output: composite_cost does
                                # not rank under the gate, and the sight
                                # that decides feasibility is invisible.
                                "rank_cost": float(rc.rank_cost),
                                "k_max_route": float(rc.k_max_route),
                                "tau_route": float(rc.tau_route),
                                "k_leg_max": float(rc.k_leg_max),
                                "clean": bool(rc.clean),
                                "feasible": bool(rc.feasible),
                                "rejected": bool(rc.rejected),
                                "rejection_reason": rc.rejection_reason or "",
                                "queue_time_s": float(rc.queue_time_s),
                                "exit_count": exit_counts.get(rc.exit_id, 0),
                                "exit_queue_ahead": queue_counts.get(rc.exit_id, 0)
                                if _cost_config(config).w_queue > 0
                                else 0,
                                "exit_capacity": float(_exit_cap),
                                "length_outside_m": (
                                    route_length_outside(
                                        rc.segments, rank_graph, fds_coverage.domain
                                    )
                                    if fds_coverage is not None
                                    else ""
                                ),
                            }
                        )
            _counted_before = rs.counted_exit
            switch = evaluate_and_reroute(
                agent_id=agent_id,
                wait_info=wait_info,
                route_state=rs,
                graph=rank_graph,
                current_time_s=current_time,
                current_fed=current_fed,
                extinction_sampler=extinction_sampler,
                fed_rate_sampler=_fed_rate_adapter,
                config=config,
                cached_segments=route_segment_cache,
                exit_counts=queue_counts,
                cognitive_map=_cmap,
                agent_position=tuple(_pos) if _pos is not None else None,
            )
            _move_holder(agent_id, _counted_before, rs.counted_exit)
            if rs.counted_exit is not None:
                agent_exits[agent_id] = rs.counted_exit
            else:
                agent_exits.pop(agent_id, None)
            if switch is not None:
                route_history.append(_route_row(switch))

        def _decide_at_flow_spawn(
            agent_id: int, wait_info: dict, chosen: str | None
        ) -> None:
            """Apply the no_known_exit mode to a flow agent as it spawns.

            An agent placed at t=0 is evaluated by the first reroute pass
            before it takes a step. A flow agent spawns between passes, and
            without this it would walk toward its scripted target, a stage
            it does not know, until the next one (C1, C4, #610). The
            default route needs no decision: the script is that route.
            """
            if reroute_config is None or stage_graph is None or chosen is not None:
                return
            if _no_known_exit(wait_info) == DEFAULT_NO_KNOWN_EXIT:
                return
            current_time = simulation.elapsed_time()
            wait_info["current_position"] = extract_agent_xy(simulation.agent(agent_id))
            rs = _prepare_route_agent(agent_id, wait_info, current_time, reroute_config)
            _reevaluate(
                agent_id,
                wait_info,
                rs,
                current_time,
                smoke_speed_model.field
                if smoke_speed_model is not None
                else _ZERO_EXTINCTION,
                {},
                reroute_config,
                stage_graph,
            )

        # Without a reroute pass, the exit choice that runs when an agent's
        # exit closes is scored as the opening choice is (#395).
        closure_config = RerouteConfig(cost_config=initial_cost_config)

        def _redirect_from_closed_exit(agent, current_time: float, cache: dict) -> None:
            """Re-choose the exit of a path agent whose exit is closed (#395).

            Runs only without a reroute pass, for an agent whose path ends
            at an exit that has closed down or has not opened yet. It
            decides once per closure, as the reroute pass would, but scored
            like its opening choice: on the map it holds, without the queue
            term, in clear air when smoke-blind. An exit that has closed
            down is the exit it leaves (``exit_closed``); one not open yet
            was never its exit, so its first open exit is ``initial``.
            When it knows no open exit it takes the default route. An exit
            that opens changes nobody's choice.
            """
            agent_id = int(agent.id)
            wait_info = agent_wait_info.get(agent_id)
            _check_path_agent(has_exit_schedule, wait_info, agent_id)
            if wait_info is None or wait_info.get("mode") != "path":
                return
            if wait_info.get("state") == "done" or stage_graph is None:
                return
            if not _heads_for_closed_exit(wait_info, stage_graph, current_time):
                return
            rs = agent_route_state.setdefault(agent_id, AgentRouteState())
            adopt_heading_exit(
                rs, wait_info, stage_graph, cognitive_maps.get(agent_id), current_time
            )
            clear_air = smoke_blind or smoke_speed_model is None
            switch = evaluate_and_reroute(
                agent_id=agent_id,
                wait_info=wait_info,
                route_state=rs,
                graph=_ranking_graph(wait_info) or stage_graph,
                current_time_s=current_time,
                current_fed=0.0
                if smoke_blind
                else fed_state.get(agent_id, {}).get("cumulative", 0.0),
                extinction_sampler=_ZERO_EXTINCTION
                if clear_air or smoke_speed_model is None
                else smoke_speed_model.field,
                fed_rate_sampler=None if smoke_blind else _fed_rate_adapter,
                config=closure_config,
                cached_segments=cache,
                cognitive_map=cognitive_maps.get(agent_id),
                agent_position=extract_agent_xy(agent),
            )
            if switch is None:
                return
            if rs.counted_exit is not None:
                agent_exits[agent_id] = rs.counted_exit
            route_history.append(_route_row(switch))

        if reroute_config is not None and stage_graph is not None:
            # Initialise all exits to zero.
            for node_id, node in stage_graph.nodes.items():
                if node.stage_type == "exit":
                    exit_counts[node_id] = 0
            # Seed from initial agent assignments.
            for agent_id_init, wi in agent_wait_info.items():
                _seed_route_state(
                    agent_id_init, wi, lookup_spawn_key(spawn_keys, agent_id_init)
                )
        # Precompute whether any zone/checkpoint has a non-trivial speed factor.
        # When none do, skip the expensive per-agent update_checkpoint_speed loop.
        _has_speed_zones = (
            any(
                math.fabs(float(info.get("speed_factor", 1.0)) - 1.0) > 1e-9
                for info in direct_steering_info.values()
            )
            if direct_steering_info
            else False
        )
        _active_speed_zones = active_steering_zones(direct_steering_info)
        _check_flow_variants(flow_distributions, spawning_info.get("stage_map", {}))
        total_progress_agents = initial_agent_count + sum(num_agents_per_source)
        planned_label = " planned" if has_flow_spawning else ""
        import time as _time

        _wall_start = _time.monotonic()
        if frame_recorder is not None:
            frame_recorder.start(
                spawning_info.get("stage_map", {}),
                (scenario.raw.get("exits") or {}).keys(),
                smoke_speed_model,
                tuple(scenario.walkable_polygon.bounds),
            )
        last_progress_time = -1.0
        # source id -> (steps without a free position, first and last time)
        deferred_spawns: dict[int, tuple[int, float, float]] = {}
        jupedsim_positions = _jupedsim_positions(simulation)
        last_progress_agents = simulation.agent_count()
        # Set when the building emptied with no flow window left open.
        stopped_empty = False
        # Set when the whole crowd stood still over the deadlock window (#760).
        deadlock_detector = DeadlockDetector()
        stopped_deadlock: Deadlock | None = None
        # First deadlock of a run that went on because a stuck agent's dose
        # reaches its threshold before the time limit (#988), and each
        # agent's time of reaching it at its latest rate (earlier of the gas
        # and heat tracks that can incapacitate).
        continued_deadlock: Deadlock | None = None
        threshold_reach_s: dict[int, float] = {}

        while simulation.elapsed_time() < scenario.max_simulation_time:
            current_time = simulation.elapsed_time()
            current_agents = simulation.agent_count()
            can_spawn = has_flow_spawning and _flow_can_spawn(
                flow_distributions,
                num_agents_per_source,
                agent_counter_per_source,
                current_time,
            )
            if current_agents == 0 and not can_spawn:
                stopped_empty = True
                break
            all_mobile_left = (
                current_agents == len(incapacitated_agents) > 0 and not can_spawn
            )
            spawned_agents = initial_agent_count + sum(agent_counter_per_source)
            evacuated_agents = max(0, spawned_agents - current_agents)
            if (
                current_time - last_progress_time >= 0.5 - TIME_EPS_S
                or current_agents != last_progress_agents
                or all_mobile_left
            ):
                wall_elapsed = _time.monotonic() - _wall_start
                wall_m, wall_s = divmod(int(wall_elapsed), 60)
                pct = (
                    int(100 * evacuated_agents / total_progress_agents)
                    if total_progress_agents
                    else 0
                )
                print(
                    f"\rEvacuated {evacuated_agents}/{total_progress_agents}{planned_label}"
                    f"  sim={current_time:.1f}s"
                    f"  wall={wall_m}m{wall_s:02d}s"
                    f"  {pct}%   ",
                    end="",
                    flush=True,
                )
                if progress_callback is not None:
                    progress_callback(
                        ProgressEvent(
                            evacuated=evacuated_agents,
                            total=total_progress_agents,
                            sim_time=current_time,
                            wall_time=wall_elapsed,
                            pct=pct,
                            incapacitated=len(incapacitated_agents),
                            not_spawned=(
                                sum(num_agents_per_source)
                                - sum(agent_counter_per_source)
                                if has_flow_spawning
                                else 0
                            ),
                        )
                    )
                last_progress_time = current_time
                last_progress_agents = current_agents
            if all_mobile_left:
                stopped_all_mobile_left = True
                break
            if deadlock_detector.due(current_time):
                mobile_positions = _mobile_positions(simulation, incapacitated_agents)
                stopped_deadlock = deadlock_detector.observe(
                    current_time,
                    mobile_positions,
                    # A crowd may wait for an exit that has yet to open (#373).
                    held=can_spawn
                    or current_time < last_exit_opening_s
                    or _deadlock_held(
                        simulation,
                        incapacitated_agents,
                        premovement_times,
                        agent_wait_info,
                    ),
                )
                rising = (
                    _agents_reaching_threshold(
                        mobile_positions,
                        threshold_reach_s,
                        scenario.max_simulation_time,
                    )
                    if stopped_deadlock is not None
                    else []
                )
                if stopped_deadlock is not None and rising:
                    if continued_deadlock is None:
                        continued_deadlock = stopped_deadlock
                        _logger.warning(
                            "Deadlock detected at t = %.1f s: the run continues "
                            "because the dose of %d stuck agent(s) reaches its "
                            "incapacitation threshold before the time limit.",
                            current_time,
                            len(rising),
                        )
                    stopped_deadlock = None
                if stopped_deadlock is not None:
                    break
            if has_flow_spawning:
                current_time = simulation.elapsed_time()

                for source_id in range(len(spawning_freqs_and_numbers)):
                    if source_id >= len(flow_distributions):
                        continue

                    flow_dist = flow_distributions[source_id]
                    if not _flow_source_due(
                        flow_dist,
                        spawning_freqs_and_numbers[source_id][0],
                        num_agents_per_source[source_id],
                        agent_counter_per_source[source_id],
                        current_time,
                    ):
                        continue

                    flow_origin = _flow_origin(flow_dist, source_id)
                    flow_radius = max_agent_radius(flow_dist["params"])
                    for _ in range(spawning_freqs_and_numbers[source_id][1]):
                        spawned_this_attempt = False
                        # O(agents) per attempt, not per candidate.
                        occupied = _occupied(
                            simulation, agent_radii, jupedsim_positions
                        )
                        selected_variant = None
                        selected_variant_info = None
                        fallback_exit_id = None

                        for j in range(len(starting_pos_per_source[source_id])):
                            pos_index = (agent_counter_per_source[source_id] + j) % len(
                                starting_pos_per_source[source_id]
                            )
                            position = starting_pos_per_source[source_id][pos_index]
                            flow_params = flow_dist["params"]
                            # Draws are keyed by the spawn this attempt would
                            # be, so a refused position does not shift them.
                            pending = pending_spawn_key(origin_counts, flow_origin)
                            added = False

                            try:
                                assigned_journey_id = None
                                assigned_stage_id = None

                                if flow_dist.get("journey_info"):
                                    distribution_journeys = flow_dist["journey_info"]
                                    total_weight = sum(
                                        variant_info["variant_data"]["percentage"]
                                        for variant_info in distribution_journeys
                                    )
                                    rand_val = (
                                        agent_rng(
                                            seed, pending, PURPOSE_VARIANT
                                        ).random()
                                        * total_weight
                                    )
                                    cumulative_weight = 0.0
                                    for variant_info in distribution_journeys:
                                        cumulative_weight += variant_info[
                                            "variant_data"
                                        ]["percentage"]
                                        if rand_val <= cumulative_weight:
                                            selected_variant_info = variant_info
                                            break
                                    if selected_variant_info is None:
                                        selected_variant_info = distribution_journeys[0]

                                    selected_variant = selected_variant_info[
                                        "variant_data"
                                    ]
                                    assigned_journey_id = selected_variant["id"]

                                    selected_stage_id = None
                                    for stage in selected_variant.get(
                                        "entry_stages", []
                                    ):
                                        if (
                                            stage in spawning_info["stage_map"]
                                            and spawning_info["stage_map"][stage] != -1
                                        ):
                                            selected_stage_id = spawning_info[
                                                "stage_map"
                                            ][stage]
                                            break
                                    if selected_stage_id is None:
                                        raise ValueError(
                                            f"No valid entry stage for variant {selected_variant.get('variant_name', selected_variant.get('id'))}"
                                        )
                                    assigned_stage_id = selected_stage_id
                                    uses_direct_steering = any(
                                        stage in direct_steering_info
                                        for stage in selected_variant.get(
                                            "actual_stages", []
                                        )
                                    )
                                    global_ds_journey_id = spawning_info.get(
                                        "global_ds_journey_id"
                                    )
                                    global_ds_stage_id = spawning_info.get(
                                        "global_ds_stage_id"
                                    )
                                    if (
                                        uses_direct_steering
                                        and global_ds_journey_id is not None
                                        and global_ds_stage_id is not None
                                    ):
                                        assigned_journey_id = global_ds_journey_id
                                        assigned_stage_id = global_ds_stage_id
                                else:
                                    nearest_exit_stage_id = _find_nearest_exit(
                                        position,
                                        stage_map=spawning_info.get("stage_map"),
                                        exits=spawning_info.get("exits"),
                                        exit_geometries=spawning_info.get(
                                            "exit_geometries"
                                        ),
                                        routing_engine=_spawn_routing_engine(),
                                        walkable=scenario.walkable_polygon,
                                    )
                                    # _find_nearest_exit returns the exit key
                                    # (e.g. "jps-exits_0") when exit_geometries
                                    # is provided, or an integer stage id
                                    # otherwise.  Resolve to the exit key for
                                    # direct_steering_info lookup.
                                    stage_map = spawning_info.get("stage_map", {})
                                    if nearest_exit_stage_id in stage_map:
                                        # Already an exit key string
                                        fallback_exit_id = nearest_exit_stage_id
                                    else:
                                        # Integer stage id – reverse-lookup
                                        stage_id_to_exit = {
                                            v: k for k, v in stage_map.items()
                                        }
                                        fallback_exit_id = stage_id_to_exit.get(
                                            nearest_exit_stage_id
                                        )
                                    nearest_journey_id = spawning_info.get(
                                        "exit_to_journey", {}
                                    ).get(nearest_exit_stage_id)
                                    if nearest_journey_id is not None:
                                        assigned_journey_id = nearest_journey_id
                                        assigned_stage_id = nearest_exit_stage_id
                                    else:
                                        global_ds_journey_id = spawning_info.get(
                                            "global_ds_journey_id"
                                        )
                                        global_ds_stage_id = spawning_info.get(
                                            "global_ds_stage_id"
                                        )
                                        if (
                                            global_ds_journey_id is None
                                            or global_ds_stage_id is None
                                        ):
                                            raise ValueError(
                                                "Missing exit journey mapping and no fallback direct-steering journey is available"
                                            )
                                        assigned_journey_id = global_ds_journey_id
                                        assigned_stage_id = global_ds_stage_id

                                agent_parameters = create_agent_parameters(
                                    model_type=spawning_info["model_type"],
                                    position=position,
                                    params=flow_params,
                                    global_params=spawning_info["global_parameters"],
                                    journey_id=assigned_journey_id,
                                    stage_id=assigned_stage_id,
                                )

                                if _crowds_agents(
                                    spawning_info["model_type"],
                                    agent_parameters,
                                    flow_radius,
                                    occupied,
                                ):
                                    continue
                                try:
                                    agent_id = simulation.add_agent(agent_parameters)
                                except RuntimeError as err:
                                    if not _refuses_position(err):
                                        raise
                                    continue
                                # From here on the agent exists, so a failure
                                # is raised rather than retried elsewhere.
                                added = True
                                key = commit_spawn_key(
                                    spawn_keys, origin_counts, agent_id, pending
                                )
                                agent_radii[agent_id] = flow_params.get("radius", 0.2)
                                jupedsim_positions[agent_id] = tuple(
                                    agent_parameters.position
                                )
                                # print(
                                #     "Spawned flow agent "
                                #     f"{agent_id} from source {source_id} at t={current_time:.2f}s "
                                #     f"pos=({float(position[0]):.3f}, {float(position[1]):.3f}) "
                                #     f"journey={getattr(agent_parameters, 'journey_id', None)} "
                                #     f"stage={getattr(agent_parameters, 'stage_id', None)}"

                                if (
                                    selected_variant
                                    and agent_wait_info is not None
                                    and direct_steering_info
                                ):
                                    path_state = build_agent_path_state(
                                        variant_data=selected_variant,
                                        journey_key=(
                                            selected_variant_info.get(
                                                "original_journey_id"
                                            )
                                            if selected_variant_info
                                            else None
                                        ),
                                        transitions=spawning_info.get(
                                            "transitions", []
                                        ),
                                        direct_steering_info=direct_steering_info,
                                        waypoint_routing=spawning_info.get(
                                            "waypoint_routing", {}
                                        ),
                                        seed=seed,
                                        agent_id=agent_id,
                                        initial_position=(
                                            float(position[0]),
                                            float(position[1]),
                                        ),
                                        agent_radius=float(
                                            flow_params.get("radius", 0.2)
                                        ),
                                        spawn_origin=flow_dist.get("dist_key"),
                                        spawn_key=key,
                                    )
                                    if path_state:
                                        agent_wait_info[agent_id] = path_state
                                        _dist_idx = flow_dist.get(
                                            "dist_index", source_id
                                        )
                                        _fam = (
                                            dist_familiarity[_dist_idx]
                                            if _dist_idx < len(dist_familiarity)
                                            else "full"
                                        )
                                        path_state["familiarity"] = _fam
                                        path_state["entrance"] = (
                                            dist_entrance[_dist_idx]
                                            if _dist_idx < len(dist_entrance)
                                            else None
                                        )
                                        path_state["no_known_exit"] = (
                                            dist_no_known_exit[_dist_idx]
                                            if _dist_idx < len(dist_no_known_exit)
                                            else None
                                        )
                                        _chosen = _initial_exit_choice(
                                            agent_id,
                                            path_state,
                                            origin=_flow_origin(flow_dist, source_id),
                                        )
                                        _seed_route_state(agent_id, path_state, key)
                                        _decide_at_flow_spawn(
                                            agent_id, path_state, _chosen
                                        )
                                elif (
                                    not selected_variant
                                    and agent_wait_info is not None
                                    and direct_steering_info
                                ):
                                    exit_id = fallback_exit_id
                                    if exit_id and exit_id in direct_steering_info:
                                        exit_info = direct_steering_info[exit_id]
                                        target_rng = agent_rng(
                                            seed, key, PURPOSE_TARGET
                                        )
                                        target = _random_point_in_polygon(
                                            exit_info["polygon"],
                                            target_rng,
                                        )
                                        stage_configs = {}
                                        for sk, info in direct_steering_info.items():
                                            stage_configs[sk] = {
                                                "polygon": info.get("polygon"),
                                                "stage_type": info.get(
                                                    "stage_type", "exit"
                                                ),
                                                "waiting_time": float(
                                                    info.get("waiting_time", 0.0)
                                                ),
                                                "waiting_time_distribution": info.get(
                                                    "waiting_time_distribution",
                                                    "constant",
                                                ),
                                                "waiting_time_std": float(
                                                    info.get("waiting_time_std", 1.0)
                                                ),
                                                "enable_throughput_throttling": bool(
                                                    info.get(
                                                        "enable_throughput_throttling",
                                                        False,
                                                    )
                                                ),
                                                "max_throughput": float(
                                                    info.get("max_throughput", 1.0)
                                                ),
                                                "speed_factor": float(
                                                    info.get("speed_factor", 1.0)
                                                ),
                                            }
                                        agent_wait_info[agent_id] = {
                                            "mode": "path",
                                            "path_choices": {},
                                            "stage_configs": stage_configs,
                                            "current_origin": flow_dist.get(
                                                "dist_key", exit_id
                                            ),
                                            "current_target_stage": exit_id,
                                            "target": target,
                                            "target_assigned": False,
                                            "state": "to_target",
                                            "wait_until": None,
                                            "step_index": 0,
                                            "agent_radius": float(
                                                flow_params.get("radius", 0.2)
                                            ),
                                            **steering_seeds(seed, key),
                                            "familiarity": dist_familiarity[
                                                flow_dist.get("dist_index", source_id)
                                            ]
                                            if flow_dist.get("dist_index", source_id)
                                            < len(dist_familiarity)
                                            else "full",
                                            "entrance": dist_entrance[
                                                flow_dist.get("dist_index", source_id)
                                            ]
                                            if flow_dist.get("dist_index", source_id)
                                            < len(dist_entrance)
                                            else None,
                                            "no_known_exit": dist_no_known_exit[
                                                flow_dist.get("dist_index", source_id)
                                            ]
                                            if flow_dist.get("dist_index", source_id)
                                            < len(dist_no_known_exit)
                                            else None,
                                        }
                                        _chosen = _initial_exit_choice(
                                            agent_id,
                                            agent_wait_info[agent_id],
                                            origin=_flow_origin(flow_dist, source_id),
                                        )
                                        _seed_route_state(
                                            agent_id, agent_wait_info[agent_id], key
                                        )
                                        _decide_at_flow_spawn(
                                            agent_id, agent_wait_info[agent_id], _chosen
                                        )

                                spawned_this_attempt = True
                                break
                            except (
                                FdsHorizonError,
                                FdsDataError,
                                ExitReplayError,
                                SpawnKeyError,
                            ):
                                raise
                            except Exception as err:
                                if added:
                                    raise
                                raise _flow_spawn_error(
                                    err, flow_dist, source_id, position
                                ) from err

                        if not spawned_this_attempt:
                            # Retried at the next step while the window lasts.
                            _defer_flow_spawn(deferred_spawns, source_id, current_time)
                            break
                        agent_counter_per_source[source_id] += 1

            if has_premovement:
                current_time = simulation.elapsed_time()
                for agent in simulation.agents():
                    agent_id = agent.id
                    if agent_id in incapacitated_agents:
                        continue
                    if (
                        agent_id in premovement_times
                        and not premovement_times[agent_id]["activated"]
                    ):
                        if (
                            current_time
                            >= premovement_times[agent_id]["premovement_time"]
                        ):
                            desired_speed = premovement_times[agent_id]["desired_speed"]
                            set_agent_desired_speed(agent, desired_speed)
                            speed_state = ensure_agent_speed_state(
                                agent_speed_state, agent_id, agent
                            )
                            speed_state["original_speed"] = float(desired_speed)
                            speed_state["active_checkpoint"] = None
                            premovement_times[agent_id]["activated"] = True
                            premovement_times[agent_id]["movement_start_s"] = float(
                                current_time
                            )

            if smoke_speed_model is not None:
                current_time = simulation.elapsed_time()
                if (
                    last_smoke_update_time is None
                    or current_time - last_smoke_update_time
                    >= smoke_speed_model.config.update_interval_s - TIME_EPS_S
                ):
                    for agent in simulation.agents():
                        agent_id = int(agent.id)
                        if agent_id in incapacitated_agents:
                            continue
                        premovement_active = (
                            agent_id in premovement_times
                            and not premovement_times[agent_id]["activated"]
                        )
                        base_speed = smoke_speed_state.get(agent_id)
                        if base_speed is None:
                            base_speed = _recorded_free_speed(
                                agent_speed_state, agent_id
                            )
                        current_speed = get_agent_desired_speed(agent)
                        if base_speed is None and current_speed is not None:
                            if current_speed > 0:
                                base_speed = float(current_speed)
                            elif agent_id in premovement_times:
                                base_speed = float(
                                    premovement_times[agent_id]["desired_speed"]
                                )
                            else:
                                base_speed = float(current_speed)
                        if base_speed is not None:
                            smoke_speed_state[agent_id] = base_speed
                        if base_speed is None:
                            raise RuntimeError(
                                "Smoke-speed updates require a documented JuPedSim runtime "
                                "speed attribute; could not read one for agent "
                                f"{agent_id} in model {type(getattr(agent, 'model', None)).__name__}."
                            )
                        x, y = extract_agent_xy(agent)
                        if x is None or y is None:
                            continue
                        sample_kwargs = (
                            {"free_speed_m_per_s": base_speed}
                            if smoke_takes_free_speed
                            else {}
                        )
                        extinction, speed_factor = smoke_speed_model.sample(
                            current_time, x, y, **sample_kwargs
                        )
                        desired_speed = base_speed * speed_factor
                        if smoke_blind:
                            # Record K only; the agent walks as in clear air.
                            speed_factor, desired_speed = 1.0, base_speed
                        elif direct_steering_info:
                            set_agent_smoke_factor(
                                agent_speed_state,
                                agent_id,
                                agent,
                                speed_factor,
                            )
                        elif not premovement_active:
                            set_agent_desired_speed(agent, desired_speed)
                        smoke_history.append(
                            {
                                "time_s": round(float(current_time), 6),
                                "agent_id": agent_id,
                                "x": float(x),
                                "y": float(y),
                                "base_speed": float(base_speed),
                                "desired_speed": float(desired_speed),
                                "speed_factor": float(speed_factor),
                                "extinction_per_m": float(extinction),
                            }
                        )
                        if smoke_domain_fields:
                            smoke_history[-1]["in_fds_domain"] = in_fds_domain(
                                smoke_domain_fields, x, y
                            )
                    last_smoke_update_time = current_time

            if fed_model is not None or heat_fed_model is not None:
                current_time = simulation.elapsed_time()
                _interval_source = (
                    fed_model if fed_model is not None else heat_fed_model
                )
                fed_update_interval_s = max(
                    0.0,
                    float(
                        getattr(
                            getattr(_interval_source, "config", None),
                            "update_interval_s",
                            0.0,
                        )
                    ),
                )
                if (
                    last_fed_update_time is None
                    or current_time - last_fed_update_time
                    >= fed_update_interval_s - TIME_EPS_S
                ):
                    for agent in simulation.agents():
                        agent_id = int(agent.id)
                        x, y = extract_agent_xy(agent)
                        if x is None or y is None:
                            continue
                        if agent_id in incapacitated_agents:
                            continue

                        cumulative = None
                        if fed_model is not None:
                            state = fed_state.setdefault(
                                agent_id,
                                {
                                    "cumulative": 0.0,
                                    "last_update_s": float(current_time),
                                },
                            )
                            dt_s = max(
                                0.0,
                                float(current_time) - float(state["last_update_s"]),
                            )
                            advance_with_components = getattr(
                                fed_model, "advance_with_components", None
                            )
                            if advance_with_components is not None:
                                inputs, components, cumulative = (
                                    advance_with_components(
                                        current_time,
                                        x,
                                        y,
                                        dt_s=dt_s,
                                        current_fed=state["cumulative"],
                                    )
                                )
                                gas_rate_per_min = float(components.total_rate_per_min)
                            else:
                                inputs, _rate_per_min, cumulative = fed_model.advance(
                                    current_time,
                                    x,
                                    y,
                                    dt_s=dt_s,
                                    current_fed=state["cumulative"],
                                )
                                components = default_fed_components(inputs)
                                gas_rate_per_min = float(_rate_per_min)
                            state["cumulative"] = float(cumulative)
                            state["last_update_s"] = float(current_time)
                        else:
                            gas_rate_per_min = 0.0
                            inputs = DefaultFedInputs()
                            components = default_fed_components(inputs)

                        heat_cumulative = None
                        if heat_fed_model is not None:
                            heat_state = heat_fed_state.setdefault(
                                agent_id,
                                {
                                    "cumulative": 0.0,
                                    "last_update_s": float(current_time),
                                },
                            )
                            heat_dt_s = max(
                                0.0,
                                float(current_time)
                                - float(heat_state["last_update_s"]),
                            )
                            (
                                heat_inputs,
                                heat_rate_per_min,
                                heat_cumulative,
                            ) = heat_fed_model.advance(
                                current_time,
                                x,
                                y,
                                dt_s=heat_dt_s,
                                current_fed=heat_state["cumulative"],
                            )
                            heat_state["cumulative"] = float(heat_cumulative)
                            heat_state["last_update_s"] = float(current_time)
                        else:
                            heat_inputs = HeatFedInputs()
                            heat_rate_per_min = 0.0
                        reach_candidates = [math.inf]
                        if (
                            fed_model is not None
                            and tenability_config is not None
                            and tenability_config.enable_incapacitation
                        ):
                            reach_candidates.append(
                                _threshold_reach_s(
                                    current_time,
                                    float(cumulative),
                                    gas_rate_per_min,
                                    _incap_threshold(agent_id),
                                )
                            )
                        if (
                            heat_fed_model is not None
                            and tenability_config is not None
                            and tenability_config.enable_heat_incapacitation
                        ):
                            reach_candidates.append(
                                _threshold_reach_s(
                                    current_time,
                                    float(heat_cumulative),
                                    float(heat_rate_per_min),
                                    _incap_heat_threshold(agent_id),
                                )
                            )
                        threshold_reach_s[agent_id] = min(reach_candidates)

                        fic_value = default_fic(inputs)
                        incapacitated_now = agent_id in incapacitated_agents
                        fic_speed_factor = 1.0
                        if (
                            tenability_config is not None
                            and not incapacitated_now
                            and agent_id not in leaving_agents
                        ):
                            gas_crossed = (
                                fed_model is not None
                                and tenability_config.enable_incapacitation
                                and cumulative is not None
                                and cumulative >= _incap_threshold(agent_id)
                            )
                            heat_crossed = (
                                heat_fed_model is not None
                                and tenability_config.enable_heat_incapacitation
                                and heat_cumulative is not None
                                and heat_cumulative >= _incap_heat_threshold(agent_id)
                            )
                            if gas_crossed or heat_crossed:
                                incapacitated_agents.add(agent_id)
                                incapacitated_cause[agent_id] = (
                                    "gas+heat"
                                    if (gas_crossed and heat_crossed)
                                    else ("gas" if gas_crossed else "heat")
                                )
                                set_agent_desired_speed(agent, 0.0)
                                incapacitated_now = True
                                # Pin the baseline too so downstream speed
                                # restorations (checkpoint / direct-steering
                                # update_checkpoint_speed, Frantzich smoke
                                # reapplication) can't un-incapacitate the
                                # agent by resetting to the pre-collapse v0.
                                speed_state = agent_speed_state.get(agent_id)
                                if speed_state is not None:
                                    speed_state["original_speed"] = 0.0
                                    speed_state["smoke_factor"] = 1.0
                                    speed_state["fic_factor"] = 1.0
                                    speed_state["active_checkpoint"] = None
                                smoke_speed_state[agent_id] = 0.0
                                _hold_incapacitated_agent(
                                    simulation, agent, spawning_info, x, y
                                )
                            elif (
                                fed_model is not None
                                and tenability_config.enable_fic_speed
                            ):
                                fic_speed_factor = irritant_speed_fraction(fic_value)
                                set_agent_fic_factor(
                                    agent_speed_state,
                                    agent_id,
                                    agent,
                                    fic_speed_factor,
                                )

                        desired_speed_now = get_agent_desired_speed(agent)
                        base_speed_logged = smoke_speed_state.get(agent_id)
                        if base_speed_logged is None and desired_speed_now is not None:
                            base_speed_logged = float(desired_speed_now)
                        effective_factor = 0.0
                        if (
                            base_speed_logged is not None
                            and base_speed_logged > 0.0
                            and desired_speed_now is not None
                        ):
                            effective_factor = float(desired_speed_now) / float(
                                base_speed_logged
                            )
                        fed_history.append(
                            {
                                "time_s": round(float(current_time), 6),
                                "agent_id": agent_id,
                                "x": float(x),
                                "y": float(y),
                                "co_percent": float(inputs.co_volume_fraction_percent),
                                "co2_percent": float(
                                    inputs.co2_volume_fraction_percent
                                ),
                                "o2_percent": float(inputs.o2_volume_fraction_percent),
                                "hcn_ppm": float(inputs.hcn_ppm),
                                "no_ppm": float(inputs.no_ppm),
                                "no2_ppm": float(inputs.no2_ppm),
                                "hcl_ppm": float(inputs.hcl_ppm),
                                "co_rate_per_min": float(components.co_rate_per_min),
                                "cn_rate_per_min": float(components.cn_rate_per_min),
                                "nox_rate_per_min": float(components.nox_rate_per_min),
                                "fld_rate_per_min": float(components.fld_rate_per_min),
                                "hv_co2": float(components.hv_co2),
                                "o2_rate_per_min": float(components.o2_rate_per_min),
                                "fed_rate_per_min": float(
                                    components.total_rate_per_min
                                ),
                                "fed_cumulative": float(cumulative)
                                if cumulative is not None
                                else 0.0,
                                "temperature_celsius": float(
                                    heat_inputs.temperature_celsius
                                ),
                                "heat_fed_rate_per_min": float(heat_rate_per_min),
                                "heat_fed_cumulative": float(heat_cumulative)
                                if heat_cumulative is not None
                                else 0.0,
                                "incapacitation_cause": incapacitated_cause.get(
                                    agent_id, ""
                                ),
                                "fic": float(fic_value),
                                "fic_speed_factor": float(fic_speed_factor),
                                "incapacitated": bool(incapacitated_now),
                                "base_speed": float(base_speed_logged)
                                if base_speed_logged is not None
                                else 0.0,
                                "desired_speed": float(desired_speed_now)
                                if desired_speed_now is not None
                                else 0.0,
                                "speed_factor": float(effective_factor),
                            }
                        )
                        for irritant in fed_irritant_columns:
                            fed_history[-1][irritant] = float(getattr(inputs, irritant))
                        fed_history[-1].update(
                            heat_endpoint_row_fields(
                                heat_endpoint,
                                float(heat_inputs.temperature_celsius),
                                heat_inputs.water_vapour_fraction,
                            )
                        )
                        fed_history[-1].update(
                            heat_flux_row_fields(
                                heat_fed_model,
                                float(heat_inputs.temperature_celsius),
                                heat_inputs.layer_temperature_celsius,
                                integrated_intensity_kw_m2=heat_inputs.integrated_intensity_kw_m2,
                                radiometer_kw_m2=heat_inputs.radiometer_kw_m2,
                            )
                        )
                        if fed_domain_fields:
                            fed_history[-1]["in_fds_domain"] = in_fds_domain(
                                fed_domain_fields, x, y
                            )
                    last_fed_update_time = current_time

            if (
                reroute_config is not None
                and stage_graph is not None
                and agent_wait_info
                and (
                    last_reroute_check_time is None
                    or simulation.elapsed_time() - last_reroute_check_time
                    >= reroute_pass_period_s - TIME_EPS_S
                )
            ):
                current_time = simulation.elapsed_time()
                extinction_sampler = (
                    smoke_speed_model.field
                    if smoke_speed_model is not None
                    else _ZERO_EXTINCTION
                )
                # Scope the route segment cache to a single reroute-check pass.
                # Segment costs depend on current_time and the time-varying smoke field,
                # so we clear any previously cached values computed at different times.
                route_segment_cache = {}
                last_reroute_check_time = current_time
                reroute_loop_agents = 0
                for agent in simulation.agents():
                    agent_id = int(agent.id)
                    if agent_id in incapacitated_agents:
                        continue
                    wait_info = agent_wait_info.get(agent_id)
                    # Agents placed at t=0 are checked at setup; this catches
                    # flow-spawned ones at the first check after they enter.
                    _check_path_agent(has_exit_schedule, wait_info, agent_id)
                    if wait_info is None or wait_info.get("mode") != "path":
                        continue
                    reroute_loop_agents += 1
                    if wait_info.get("state") == "done":
                        continue
                    rs = _prepare_route_agent(
                        agent_id, wait_info, current_time, reroute_config
                    )
                    # Force the very first evaluation to happen immediately (at
                    # spawn), regardless of the staggering offset, so agents that
                    # know a better route than their scripted spawn journey — e.g.
                    # a 'full' agent that can head straight for the exit — commit
                    # to it before drifting along the default path. Later
                    # evaluations keep the staggered cadence.
                    first_eval = rs.last_eval_time_s == -math.inf
                    # An agent heading for a closed exit re-decides now, from
                    # the exit it walks to (#395 R-B).
                    if has_exit_schedule and _heads_for_closed_exit(
                        wait_info, stage_graph, current_time
                    ):
                        first_eval = True
                        _counted = rs.counted_exit
                        adopt_heading_exit(
                            rs,
                            wait_info,
                            stage_graph,
                            cognitive_maps.get(agent_id),
                            current_time,
                        )
                        _move_holder(agent_id, _counted, rs.counted_exit)
                    if not first_eval and not should_reevaluate(
                        current_time, rs, reroute_config.reevaluation_interval_s
                    ):
                        continue
                    if reroute_debug_samples < 5:
                        source = wait_info.get("current_origin") or wait_info.get(
                            "current_target_stage"
                        )
                        _logger.debug(
                            "Reroute debug agent: "
                            f"time={current_time:.2f} "
                            f"agent={agent_id} "
                            f"origin={wait_info.get('current_origin')} "
                            f"target={wait_info.get('current_target_stage')} "
                            f"source={source} "
                            f"state={wait_info.get('state')} "
                            f"in_graph={source in stage_graph.nodes if source is not None else False}"
                        )
                        reroute_debug_samples += 1
                    _reevaluate(
                        agent_id,
                        wait_info,
                        rs,
                        current_time,
                        extinction_sampler,
                        route_segment_cache,
                        reroute_config,
                        stage_graph,
                    )
                if not reroute_debug_printed:
                    _logger.debug(
                        "Reroute debug pass: "
                        f"time={current_time:.2f} "
                        f"path_agents={reroute_loop_agents} "
                        f"route_cost_rows={len(route_cost_history)} "
                        f"switches={len(route_history)}"
                    )
                    reroute_debug_printed = True

            if (
                reroute_config is None
                and has_exit_schedule
                and (
                    last_reroute_check_time is None
                    or simulation.elapsed_time() - last_reroute_check_time
                    >= reroute_pass_period_s - TIME_EPS_S
                )
            ):
                # The one-second check of the reroute pass, for runs without
                # one: only agents whose exit is closed re-decide (#395).
                current_time = simulation.elapsed_time()
                last_reroute_check_time = current_time
                closure_cache: dict = {}
                for agent in simulation.agents():
                    if int(agent.id) in incapacitated_agents:
                        continue
                    _redirect_from_closed_exit(agent, current_time, closure_cache)

            if direct_steering_info:
                current_time = simulation.elapsed_time()
                agents_by_id = {}
                live_agent_ids = set()
                _need_speed_update = _has_speed_zones or (
                    smoke_speed_model is not None and not smoke_blind
                )
                for agent in simulation.agents():
                    agent_id = int(agent.id)
                    live_agent_ids.add(agent_id)
                    if agent_wait_info:
                        agents_by_id[agent_id] = agent
                    if _need_speed_update:
                        x, y = extract_agent_xy(agent)
                        if x is None or y is None:
                            continue
                        if agent_id in incapacitated_agents:
                            continue
                        update_checkpoint_speed(
                            agent_speed_state,
                            direct_steering_info,
                            agent_id,
                            agent,
                            None,
                            None,
                            x,
                            y,
                            active_zones=_active_speed_zones,
                        )
                if agent_speed_state:
                    for tracked_agent_id in list(agent_speed_state.keys()):
                        if tracked_agent_id not in live_agent_ids:
                            agent_speed_state.pop(tracked_agent_id, None)
                if agent_route_state:
                    for tracked_agent_id in list(agent_route_state.keys()):
                        if tracked_agent_id not in live_agent_ids:
                            removed_state = agent_route_state.pop(
                                tracked_agent_id, None
                            )
                            _gone_map = cognitive_maps.pop(tracked_agent_id, None)
                            if _gone_map is not None:
                                knowledge_history.extend(
                                    _knowledge_rows(tracked_agent_id, _gone_map)
                                )
                            _counted = (
                                removed_state.counted_exit
                                if removed_state is not None
                                else None
                            )
                            if _counted in exit_counts:
                                exit_counts[_counted] = max(
                                    0, exit_counts[_counted] - 1
                                )

            if direct_steering_info and agent_wait_info:
                for agent_id, wait_info in list(agent_wait_info.items()):
                    if wait_info.get("mode") != "path":
                        continue
                    agent = agents_by_id.get(agent_id)
                    if agent is None:
                        continue

                    state = wait_info.get("state", "to_target")
                    x, y = extract_agent_xy(agent)
                    if x is None or y is None:
                        continue
                    wait_info["current_position"] = (x, y)
                    if agent_id in incapacitated_agents:
                        continue

                    if state == "done":
                        update_checkpoint_speed(
                            agent_speed_state,
                            direct_steering_info,
                            agent_id,
                            agent,
                            None,
                            None,
                            x,
                            y,
                            active_zones=_active_speed_zones,
                        )
                        continue

                    current_target_stage = wait_info.get("current_target_stage")
                    stage_cfg = wait_info.get("stage_configs", {}).get(
                        current_target_stage, {}
                    )
                    target = wait_info.get("target")

                    if state == "to_target":
                        update_checkpoint_speed(
                            agent_speed_state,
                            direct_steering_info,
                            agent_id,
                            agent,
                            current_target_stage,
                            stage_cfg,
                            x,
                            y,
                            active_zones=_active_speed_zones,
                        )
                        if not wait_info.get("target_assigned", False):
                            assign_agent_target(agent, target)
                            wait_info["target_assigned"] = True

                        if looking(wait_info):
                            _step_look(agent_id, agent, wait_info, x, y, current_time)
                            continue

                        stage_type = stage_cfg.get("stage_type")
                        reached_target = reached_stage(
                            x,
                            y,
                            target,
                            stage_cfg,
                            wait_info.get("agent_radius", 0.2),
                        )

                        if reached_target and stage_closed(
                            stage_graph, current_target_stage, current_time
                        ):
                            # A closed exit accepts no one; the reroute pass
                            # sends the agent elsewhere, or back to look (#946).
                            wait_info["at_closed_exit"] = current_target_stage
                            continue

                        if reached_target:
                            enable_throttling = stage_cfg.get(
                                "enable_throughput_throttling", False
                            )
                            max_throughput = float(stage_cfg.get("max_throughput", 1.0))
                            wp_key = current_target_stage
                            if enable_throttling and wp_key and max_throughput > 0:
                                min_interval = 1.0 / max_throughput
                                tracker = checkpoint_throughput_tracker.get(
                                    wp_key,
                                    {"last_exit_time": -9999},
                                )
                                if (
                                    current_time - tracker.get("last_exit_time", -9999)
                                    < min_interval
                                ):
                                    continue
                                checkpoint_throughput_tracker[wp_key] = {
                                    "last_exit_time": current_time
                                }

                            if stage_type == "exit":
                                agent_exits[agent_id] = current_target_stage
                                exit_in_map[agent_id] = _knows(
                                    agent_id, current_target_stage
                                )
                                try:
                                    simulation.mark_agent_for_removal(agent_id)
                                except Exception as e:
                                    _logger.warning(
                                        "Failed to remove agent %s: %s", agent_id, e
                                    )
                                else:
                                    last_exit_time = current_time
                                    marked_for_removal.add(agent_id)
                                    if frame_recorder is not None:
                                        frame_recorder.leaves(
                                            agent_id, current_target_stage
                                        )
                                wait_info["state"] = "done"
                                continue

                            wait_time = sample_wait_time(
                                stage_cfg,
                                wait_info.get(
                                    "wait_seed", wait_info.get("base_seed", 0)
                                ),
                                wait_info.get("step_index", 0),
                            )
                            if wait_time > 0:
                                wait_info["state"] = "waiting"
                                wait_info["wait_until"] = current_time + wait_time
                            else:
                                _arrive(agent_id, wait_info, x, y, current_time)
                        continue

                    if state == "waiting":
                        update_checkpoint_speed(
                            agent_speed_state,
                            direct_steering_info,
                            agent_id,
                            agent,
                            current_target_stage,
                            stage_cfg,
                            x,
                            y,
                            active_zones=_active_speed_zones,
                        )
                        if current_time >= float(
                            wait_info.get("wait_until", current_time)
                        ):
                            _arrive(agent_id, wait_info, x, y, current_time)
                        continue

                    if state == "idle" and not wait_info.get("target_assigned", True):
                        # An agent stopped by the reroute pass stands on the
                        # point it was given (#610).
                        if wait_info.get("target") is None:
                            wait_info["target"] = (x, y)
                        assign_agent_target(agent, wait_info["target"])
                        wait_info["target_assigned"] = True

            if collect_cognitive_map_history:
                # Cognitive maps only ever grow, so the pair of sizes is a
                # faithful change detector and lets a long run record one row
                # per learning event instead of one per agent per timestep.
                for _aid, _map in cognitive_maps.items():
                    _size = (len(_map.known_nodes), len(_map.known_edges))
                    if _cmap_seen.get(_aid) == _size:
                        continue
                    _cmap_seen[_aid] = _size
                    cognitive_map_history.append(
                        {
                            "time_s": current_time,
                            "agent_id": _aid,
                            "familiarity": _map.familiarity,
                            "known_nodes": sorted(_map.known_nodes),
                            "known_edges": sorted(_map.known_edges),
                        }
                    )

            # Read only by a flow spawn at the next step.
            if has_flow_spawning and _flow_spawn_due(
                flow_distributions,
                spawning_freqs_and_numbers,
                num_agents_per_source,
                agent_counter_per_source,
                simulation.elapsed_time() + simulation.delta_time(),
                simulation.delta_time(),
            ):
                jupedsim_positions = _jupedsim_positions(simulation)
            simulation.iterate()
            leaving_agents = {int(a) for a in simulation.removed_agents()}
            if leaving_agents:
                last_exit_time = simulation.elapsed_time()
            # Exit time: the clock after the step that removed the agent,
            # for stage exits and for agents marked for removal alike.
            for removed_id in leaving_agents | marked_for_removal:
                exit_times.setdefault(removed_id, simulation.elapsed_time())
            marked_for_removal.clear()
            removed_dead = leaving_agents & incapacitated_agents
            if removed_dead:
                raise RuntimeError(
                    f"Incapacitated agent(s) {sorted(removed_dead)} were removed "
                    f"by JuPedSim at t={simulation.elapsed_time():.2f} s; an "
                    "incapacitated agent must stay in the building."
                )
            if frame_recorder is not None:
                frame_recorder.after_step(
                    simulation,
                    incapacitated=frozenset(incapacitated_agents),
                    not_spawned=_not_spawned(
                        has_flow_spawning,
                        num_agents_per_source,
                        agent_counter_per_source,
                    ),
                )

        if frame_recorder is not None:
            frame_recorder.finish(
                simulation,
                incapacitated=frozenset(incapacitated_agents),
                not_spawned=_not_spawned(
                    has_flow_spawning, num_agents_per_source, agent_counter_per_source
                ),
            )
        if look_counts["looks"] or look_counts["timeouts"]:
            _logger.info(
                "Looks from a node point before a patrol: %d, given up: %d",
                look_counts["looks"],
                look_counts["timeouts"],
            )
        if _fed_rate_adapter is not None:
            _logger.debug(
                "FED-rate memo: %d hits, %d misses, %d clears",
                _fed_rate_adapter.hits,
                _fed_rate_adapter.misses,
                _fed_rate_adapter.clears,
            )
        final_total_agents = initial_agent_count
        if has_flow_spawning:
            final_total_agents += sum(agent_counter_per_source)
        final_evacuated = max(0, final_total_agents - simulation.agent_count())
        wall_elapsed = _time.monotonic() - _wall_start
        wall_m, wall_s = divmod(int(wall_elapsed), 60)
        print(
            f"\rEvacuated {final_evacuated}/{total_progress_agents}{planned_label}"
            f"  sim={simulation.elapsed_time():.1f}s"
            f"  wall={wall_m}m{wall_s:02d}s"
            f"  done   "
        )
        for line in _deferred_spawn_lines(
            deferred_spawns,
            flow_distributions,
            num_agents_per_source,
            agent_counter_per_source,
        ):
            print(line)

        evacuation_time = simulation.elapsed_time()
        remaining = simulation.agent_count()
        counts = _outcome_counts(
            initial_agent_count,
            has_flow_spawning,
            num_agents_per_source,
            agent_counter_per_source,
            remaining,
        )
        total_agents = counts.total
        not_spawned = counts.not_spawned
        completed = counts.completed
        if len(incapacitated_agents) > remaining:
            raise RuntimeError(
                f"{len(incapacitated_agents)} agents incapacitated but only "
                f"{remaining} left in the building at the end of the run; an "
                "incapacitated agent was removed."
            )
        if completed:
            end_reason = "all_evacuated"
        elif stopped_empty:
            end_reason = "flows_closed"
        elif stopped_all_mobile_left:
            end_reason = "all_mobile_left"
        elif stopped_deadlock is not None:
            end_reason = "deadlock"
        else:
            end_reason = "time_limit"
        metrics = {
            "success": completed,
            "status": "completed" if completed else "incomplete",
            "end_reason": end_reason,
            "evacuation_time": round(evacuation_time, 2),
            "last_exit_time": (
                None if last_exit_time is None else round(last_exit_time, 2)
            ),
            "total_agents": total_agents,
            "agents_evacuated": counts.evacuated,
            "agents_remaining": remaining,
            "agents_not_spawned": not_spawned,
            "flow_spawns_deferred": sum(c for c, _, _ in deferred_spawns.values()),
            "all_evacuated": remaining == 0,
            "frame_rate": 1.0 / (step_s * output_stride(dt)),
            "dt": step_s,
            "seed": seed,
            "walkable_polygon": scenario.walkable_polygon,
        }
        # Agents a fill mode placed of its upper bound (#436); only decks
        # with one get the key.
        if spawning_info.get("fill_placement"):
            metrics["fill_placement"] = spawning_info["fill_placement"]
        # The stuck agents of a run stopped by the deadlock rule (#760); only
        # such a run gets the key.
        # The first deadlock of a run that went on (#988) is reported too,
        # with ended_run false.
        reported_deadlock = stopped_deadlock or continued_deadlock
        if reported_deadlock is not None:
            metrics["deadlock"] = {
                **reported_deadlock.to_dict(),
                "ended_run": stopped_deadlock is not None,
            }
        # Only agents that were given an exit can have taken a replayed one.
        _warn_unused_replay(replay_exits, {aid: spawn_keys[aid] for aid in agent_exits})
        if smoke_speed_model is not None:
            metrics["smoke_history_samples"] = len(smoke_history)
        metrics["fed_enabled"] = fed_model is not None
        if fed_model is not None:
            metrics["fed_history_samples"] = len(fed_history)
            metrics["fed_max"] = max(
                (row["fed_cumulative"] for row in fed_history),
                default=0.0,
            )
        if heat_fed_model is not None:
            metrics["heat_fed_history_samples"] = len(fed_history)
            metrics["heat_fed_max"] = max(
                (row["heat_fed_cumulative"] for row in fed_history),
                default=0.0,
            )

        if heat_endpoint is not None and heat_fed_model is not None:
            summary = _report_heat_humidity(fed_history)
            # Without a water-vapour slice the metrics stay as before #272.
            if summary["humidity"] != "unknown":
                metrics["heat_humidity"] = summary

        if fds_coverage is not None:
            metrics["fds_coverage"] = fds_coverage.to_dict()
            metrics["fds_outside"] = _report_outside(
                smoke_history, fed_history, smoke_speed_model, fed_model, heat_fed_model
            )

        # A run without rerouting switches routes only when an exit closes.
        # The key is present whenever the history has rows; an agent's first
        # decision is not a switch (#733).
        records_routes = reroute_config is not None or has_exit_schedule
        if records_routes and route_history:
            metrics["route_switches"] = count_route_switches(route_history)
        # Agents that left through an exit absent from their map: on the
        # default route, the FDS+Evac counterpart, this is modeller knowledge
        # (#610).
        metrics["agents_left_by_unknown_exit"] = sum(
            1 for known in exit_in_map.values() if not known
        )
        if reroute_config is not None and collect_route_cost_history:
            metrics["route_cost_samples"] = len(route_cost_history)
        if collect_cognitive_map_history:
            metrics["cognitive_map_events"] = len(cognitive_map_history)

        try:
            manifest_file = write_manifest(
                output_file,
                seed=seed,
                agent_seeding=SEEDING_SCHEME,
                scenario_path=scenario.source_path,
                dt=step_s,
                fds_dir=fds_dir_from_models(
                    smoke_speed_model, fed_model, heat_fed_model
                ),
                heat_endpoint=heat_endpoint,
                heat_humidity=metrics.get("heat_humidity"),
                heat_fed_method=getattr(heat_fed_model, "method", None),
                heat_flux_parameters=(
                    heat_fed_model.heat_flux_parameters()
                    if heat_fed_model is not None
                    and getattr(heat_fed_model, "method", None) == "total-flux"
                    else None
                ),
                heat_clothing=(
                    heat_fed_model.convective_clothing()
                    if heat_fed_model is not None
                    and hasattr(heat_fed_model, "convective_clothing")
                    else None
                ),
                heat_fed_threshold_override=(
                    tenability_config.heat_fed_threshold
                    if heat_fed_model is not None and tenability_config is not None
                    else None
                ),
                smoke_blind=smoke_blind,
                fds_coverage=metrics.get("fds_coverage"),
                fds_outside=metrics.get("fds_outside"),
                outcome={
                    # A manifest exists only for a run that finished (#535).
                    "execution": "finished",
                    **{
                        key: metrics[key]
                        for key in (
                            "status",
                            "end_reason",
                            "agents_remaining",
                            "agents_not_spawned",
                            "deadlock",
                        )
                        if key in metrics
                    },
                },
                sfm=(
                    sfm_model_settings(scenario.sim_params)
                    if scenario.model_type == "SocialForceModel"
                    else None
                ),
                replay_exits=(
                    None
                    if replay_exits is None
                    else {
                        "agents": len(replay_exits),
                        "sha256": _replay_digest(replay_exits),
                    }
                ),
            )
        except (OSError, ValueError) as exc:
            _logger.warning("Could not write the run manifest: %s", exc)
            manifest_file = None

        result = ScenarioResult(
            metrics=metrics,
            sqlite_file=output_file,
            manifest_file=manifest_file,
            smoke_history=smoke_history if smoke_speed_model is not None else None,
            fed_history=fed_history
            if (fed_model is not None or heat_fed_model is not None)
            else None,
            route_history=route_history if records_routes else None,
            route_cost_history=(
                route_cost_history
                if reroute_config is not None and collect_route_cost_history
                else None
            ),
            cognitive_map_history=(
                cognitive_map_history if collect_cognitive_map_history else None
            ),
            knowledge_history=(
                _sorted_knowledge(knowledge_history, cognitive_maps)
                if collect_cognitive_map_history
                else None
            ),
            pre_evacuation_times=pre_evacuation_rows(premovement_times),
            agent_distributions=dict(spawning_info.get("agent_distributions", {})),
            exit_history=[
                {
                    "agent_id": agent_id,
                    "origin": origin,
                    "spawn_index": index,
                    "exit_id": agent_exits[agent_id],
                    "exit_in_map": exit_in_map.get(
                        agent_id, _knows(agent_id, agent_exits[agent_id])
                    ),
                }
                for agent_id, (origin, index) in spawn_keys.items()
                if agent_id in agent_exits
            ],
            run_settings=run_settings(
                seed=seed,
                smoke_speed_model=smoke_speed_model,
                fed_model=fed_model,
                heat_fed_model=heat_fed_model,
                tenability_config=tenability_config,
                reroute_config=reroute_config,
                vis_model=vis_model,
                smoke_blind=smoke_blind,
                replay_exits=replay_exits,
                require_fds_coverage=require_fds_coverage,
            ),
            agents_incapacitated=len(incapacitated_agents),
            exit_times=exit_times,
            heat_evaluated=heat_fed_model is not None,
        )
        result_built = True
        return result
    finally:
        if writer is not None:
            try:
                writer.close()
            except Exception:
                pass
        if config_tmp is not None:
            try:
                os.unlink(config_tmp.name)
            except Exception:
                pass
        if not result_built:
            _remove_run_files(output_file)
