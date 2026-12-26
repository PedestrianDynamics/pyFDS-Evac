import importlib.util
import json
import logging
import math
import random
import re
import subprocess
import sys
from collections import defaultdict
from typing import Any

import jupedsim as jps
import numpy as np
import pedpy
import shapely
from shapely.geometry import Point, Polygon
from shapely.ops import unary_union

from .agent_params import (
    _SPAWN_DEFAULT_TYPES,
    DEFAULT_SPAWN_PARAMS,  # noqa: F401  (tests read it from here)
    SAMPLED_RADIUS_MIN_M,
    SpawnConfigError,
    _deck_spawn_defaults,
    _normalized_flow_schedule,
    _spawn_value,
    max_agent_radius,
    normalize_distribution_speed_aliases,
    parameters_as_dict,
)
from .agent_seed import (
    INITIAL_ORIGIN,
    PURPOSE_AGENT_VALUES,
    PURPOSE_FILL_POSITIONS,
    PURPOSE_FILL_SHUFFLE,
    PURPOSE_FLOW_POSITIONS,
    PURPOSE_FLOW_SHUFFLE,
    PURPOSE_PATH_CHOICE,
    PURPOSE_POSITIONS,
    PURPOSE_PREMOVEMENT,
    PURPOSE_SHUFFLE,
    PURPOSE_TARGET,
    SpawnKey,
    agent_rng,
    assign_spawn_key,
    distribution_seed,
    steering_seeds,
)
from .premovement_distributions import (
    CVM2_PREMOVEMENT_PRESETS,
    PREMOVEMENT_PRESETS,
    create_premovement_distribution,
)
from .time_step import DEFAULT_DT_S, dt_from_params

_logger = logging.getLogger(__name__)

# AnticipationVelocityModel ``wall_buffer_distance`` [m]. pyFDS-Evac choice:
# JuPedSim's default is 0.1 m and has no published source. An agent whose
# target lies behind a wall stops at r + b, so 0.1 leaves a flush exit 0.2 m
# deep unreachable at r = 0.15 (#975: 0 of 6 out, 6 of 6 with 0.0).
AVM_WALL_BUFFER_M = 0.0

_AGENT_MODEL_TYPES = (
    "CollisionFreeSpeedModel",
    "CollisionFreeSpeedModelV2",
    "GeneralizedCentrifugalForceModel",
    "SocialForceModel",
    "AnticipationVelocityModel",
    "WarpDriverModel",
)
"""Model types ``create_agent_parameters`` accepts (= ``scenario._MODEL_BUILDERS``)."""

_DISTRIBUTION_ERRORS = (
    jps.AgentNumberError,  # distribute_by_number
    jps.IncorrectParameterError,
    jps.NegativeValueError,
    jps.OverlappingCirclesError,
)
"""Errors of ``distribute_by_number`` (JuPedSim 1.4.2)."""

_PLACEMENT_ERRORS = (
    RuntimeError,  # Simulation.add_agent: outside the area, too close
    *_DISTRIBUTION_ERRORS,
)
"""Errors of the JuPedSim placement calls.

JuPedSim 1.4.2: ``distribute_by_number`` raises the four distribution errors,
``Simulation.add_agent`` raises ``RuntimeError``.
"""


class _AgentPlacementError(Exception):
    """The position distribution or ``add_agent`` failed."""


class SpawnCapacityError(ValueError):
    """A distribution asks for more agents than its spawn area can hold."""


class AgentInsertionError(RuntimeError):
    """JuPedSim refused an agent at a position the sampler had given."""


#: Errors of a spawn or insertion check: the configuration was refused, not
#: the simulation broken. A front end words them as a rejection (#535), the
#: CLI as one ``error:`` line (#692). A new check of this kind raises one of
#: these types, or joins this tuple.
CONFIGURATION_ERRORS = (SpawnCapacityError, SpawnConfigError, AgentInsertionError)


def _capacity_error(dist_keys, requested, capacity) -> SpawnCapacityError:
    """Name the distributions, the requested count and the capacity."""
    names = ", ".join(f"'{key}'" for key in dist_keys)
    label = "Distributions" if len(dist_keys) > 1 else "Distribution"
    return SpawnCapacityError(
        f"{label} {names}: requested {requested} agents "
        f"but area can hold at most ~{capacity}. "
        f"Reduce the number of agents or enlarge the distribution area."
    )


def _unplaced_error(dist_keys, requested, capacity, error) -> SpawnCapacityError:
    """Name the distributions when the sampler places fewer than requested (#702).

    The count passed the capacity check, so the estimate is named as the
    upper bound it is, next to JuPedSim's own message.
    """
    names = ", ".join(f"'{key}'" for key in dist_keys)
    label = "Distributions" if len(dist_keys) > 1 else "Distribution"
    return SpawnCapacityError(
        f"{label} {names}: could not place the {requested} requested agents "
        f"({error}). The capacity estimate ~{capacity} is an upper bound. "
        f"Reduce the number of agents or enlarge the distribution area."
    )


def _insertion_error(dist_key, error) -> AgentInsertionError:
    """Name the distribution whose agent ``Simulation.add_agent`` refused."""
    return AgentInsertionError(
        f"Distribution '{dist_key}': JuPedSim could not add an agent "
        f"to the simulation ({error})."
    )


def _placing(call, *args, **kwargs):
    """Run one placement call; report its failure as ``_AgentPlacementError``."""
    try:
        return call(*args, **kwargs)
    except _PLACEMENT_ERRORS as error:
        raise _AgentPlacementError(str(error)) from error


DEFAULT_PREMOVEMENT_S = 10.0
"""Pre-movement time [s] used when a distribution sets none (FDS+Evac PRE_MEAN)."""


def _convert_distribution_spawn_values(params: dict[str, Any], dist_id: Any) -> None:
    """Convert and range-check a distribution's own spawn values in place (#649).

    The deck-wide rule of ``_deck_spawn_value``, except that ``v0`` may be
    0: a spawn area of stationary agents sets it (the ISO 13571 stationary
    FED checks do). Only keys the distribution sets are read. ``null`` is
    unset, as for the deck-wide values: the key is removed, so the area
    takes the deck default. A ``ValueError`` names the distribution and the
    key the deck set (``desired_speed`` when that alias gave ``v0``).
    ``number`` is left as set in a percentage mode, which does not read it.
    """
    for key in _SPAWN_DEFAULT_TYPES:
        if key not in params:
            continue
        if key == "number" and params.get("distribution_mode") in _PERCENTAGE_MODES:
            # Not read by a percentage mode (#436), so not checked either.
            continue
        if params[key] is None:
            del params[key]
            continue
        shown = "desired_speed" if key == "v0" and "desired_speed" in params else key
        name = f"Distribution {dist_id!r}: {shown}"
        params[key] = _spawn_value(key, params[key], name, zero_v0=True)


def _convert_flow_schedule(params: dict[str, Any], dist_id: Any) -> None:
    """Normalise a distribution's ``flow_schedule`` and ``initial_number`` (#390).

    The schedule is read as ``Scenario.set_flow_schedule`` reads it, alias
    keys and all, and sorted. ``initial_number`` is read as ``number``
    beside a schedule and dropped without one; ``null`` is unset. A
    ``SpawnConfigError`` names the distribution and the key.
    """
    try:
        params["flow_schedule"] = _normalized_flow_schedule(params)
    except SpawnConfigError as error:
        raise SpawnConfigError(
            f"Distribution {dist_id!r}: flow_schedule: {error}"
        ) from error
    if params.get("initial_number") is None or not params["flow_schedule"]:
        # Without a schedule initial_number is not read, so not checked.
        params.pop("initial_number", None)
        return
    name = f"Distribution {dist_id!r}: initial_number"
    try:
        value = _spawn_value("number", params["initial_number"], name)
    except ValueError as error:
        raise SpawnConfigError(str(error)) from error
    params["initial_number"] = value


_PRESET_CONFLICTS = (
    "premovement_distribution",
    "premovement_param_a",
    "premovement_param_b",
)


def _apply_premovement_preset(params: dict, dist_id: Any) -> dict:
    """Turn ``premovement_preset`` into a constant pre-movement (#418).

    The preset names a row of C/VM2 Table 3.3; it cannot be combined with
    the distribution keys or with ``use_premovement: false``.
    """
    if "premovement_preset" not in params:
        return params
    name = params["premovement_preset"]
    if name is None:
        return {k: v for k, v in params.items() if k != "premovement_preset"}
    if not isinstance(name, str) or name not in CVM2_PREMOVEMENT_PRESETS:
        raise ValueError(
            f"Distribution {dist_id!r}: unknown premovement_preset {name!r}; "
            f"one of {sorted(CVM2_PREMOVEMENT_PRESETS)}"
        )
    clash = [k for k in _PRESET_CONFLICTS if k in params]
    if params.get("use_premovement") is False:
        clash.append("use_premovement: false")
    if clash:
        raise ValueError(
            f"Distribution {dist_id!r}: premovement_preset cannot be combined "
            f"with {', '.join(clash)}"
        )
    seconds = CVM2_PREMOVEMENT_PRESETS[name]
    if not params.get("use_flow_spawning", False):
        _logger.info(
            "Distribution '%s': pre-movement %s, constant %.0f s (C/VM2 Table 3.3)",
            dist_id,
            name,
            seconds,
        )
    rest = {k: v for k, v in params.items() if k != "premovement_preset"}
    return {
        **rest,
        "use_premovement": True,
        "premovement_distribution": "constant",
        "premovement_param_a": seconds,
    }


def _apply_default_premovement(params: dict, dist_id: Any) -> dict:
    """Give a distribution that sets no pre-movement the FDS+Evac default.

    A distribution with none of ``use_premovement`` or ``premovement_*`` gets a
    constant ``DEFAULT_PREMOVEMENT_S`` delay, as FDS+Evac does, and a warning,
    because the FDS+Evac guide advises against relying on it. Any explicit
    setting, including ``use_premovement: false``, is left alone, and
    flow-spawned distributions, which have no pre-movement, are skipped.
    """
    if params.get("use_flow_spawning", False):
        return params
    if any(k == "use_premovement" or k.startswith("premovement_") for k in params):
        return params
    _logger.warning(
        "Distribution '%s' sets no pre-movement; using the FDS+Evac default, a "
        "constant %.0f s. Set use_premovement and the premovement_* keys from "
        "data for your occupancy, or use_premovement: false for none.",
        dist_id,
        DEFAULT_PREMOVEMENT_S,
    )
    return {
        **params,
        "use_premovement": True,
        "premovement_distribution": "constant",
        "premovement_param_a": DEFAULT_PREMOVEMENT_S,
    }


def _premovement_offset(params: dict, dist_id: Any) -> float | None:
    """``premovement_offset_s`` [s] of a spawn area, or None when absent.

    Added to every sampled pre-movement time, so no agent starts before
    it (FDS+Evac's detection time, which precedes the reaction time).
    """
    if "premovement_offset_s" not in params:
        return None
    value = params["premovement_offset_s"]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"Distribution {dist_id!r}: premovement_offset_s must be a number "
            f"of seconds, got {value!r}"
        )
    if not (math.isfinite(value) and value >= 0):
        raise ValueError(
            f"Distribution {dist_id!r}: premovement_offset_s must be finite and "
            f">= 0, got {value!r}"
        )
    return float(value)


def _copy_premovement_offset(params: dict, target: dict, dist_id: Any) -> None:
    """Check ``premovement_offset_s`` at load and copy it into *target*.

    Both set-up paths (with and without journeys) rebuild the spawn
    parameters from a fixed key list; a key left out of it is silently
    dropped. Checking here also reports a bad value before agent placement,
    whose errors are reported as placement failures.
    """
    if "premovement_offset_s" not in params:
        return
    _premovement_offset(params, dist_id)
    if not params.get("use_flow_spawning", False) and not params.get(
        "use_premovement", False
    ):
        _premovement_offset_unused(params, dist_id)
    target["premovement_offset_s"] = params["premovement_offset_s"]


def _offset_times(times, params: dict, dist_id: Any):
    """*times* shifted by the spawn area's ``premovement_offset_s``, if any."""
    offset = _premovement_offset(params, dist_id)
    return times if offset is None else times + offset


def _premovement_offset_unused(params: dict, dist_id: Any) -> None:
    """An offset without pre-movement would be silently ignored: refuse it."""
    if "premovement_offset_s" in params:
        raise ValueError(
            f"Distribution {dist_id!r}: premovement_offset_s needs "
            "use_premovement: true and a premovement_distribution"
        )


def _premovement_params(dist_type: str, param_a, param_b) -> dict:
    """Return the (a, b) of a pre-movement distribution, falling back to presets.

    Both parameters must be given for either to take effect, except for
    ``constant``, which has only ``a``.
    """
    if param_a is not None and (param_b is not None or dist_type == "constant"):
        return {"a": param_a, "b": param_b}
    return PREMOVEMENT_PRESETS.get(dist_type, PREMOVEMENT_PRESETS["gamma"])


required_packages = [
    ("jupedsim", "jupedsim"),
    ("shapely", "shapely"),
    ("numpy", "numpy"),
    ("matplotlib", "matplotlib"),
    ("pedpy", "pedpy"),
    ("ezdxf", "ezdxf"),
    ("plotly", "plotly"),
    ("geopandas", "geopandas"),
    ("typer", "typer"),
    ("nbformat", "nbformat"),
]


def is_package_installed(import_name: str) -> bool:
    """Check if packages is installed."""
    return importlib.util.find_spec(import_name) is not None


def install_if_missing(pip_name: str, import_name: str = None):
    """Pip install missing packages."""
    import_name = import_name or pip_name
    if not is_package_installed(import_name):
        print(f"Installing {pip_name}...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", pip_name])
    else:
        print(f"{pip_name} already installed.")


def _sfm_obstacle_scale(global_params) -> float:
    """``sfm_obstacle_scale`` (default 2000, JuPedSim's), validated."""
    from .scenario import sfm_parameter  # scenario imports this module lazily

    params = vars(global_params) if global_params is not None else {}
    return sfm_parameter(params, "sfm_obstacle_scale", 2000.0)


def create_agent_parameters(
    model_type: str,
    position: tuple,
    params: dict,
    global_params=None,
    journey_id=None,
    stage_id=None,
):
    """Create appropriate agent parameters based on the model type"""

    def _construct_with_fallbacks(factory, primary_kwargs, *fallback_kwargs_sets):
        try:
            return factory(**primary_kwargs)
        except TypeError as error:
            if "unexpected keyword argument" not in str(error):
                raise
        for fallback_kwargs in fallback_kwargs_sets:
            try:
                return factory(**fallback_kwargs)
            except TypeError as error:
                if "unexpected keyword argument" not in str(error):
                    raise
        return factory(**primary_kwargs)

    base_params = {
        "position": position,
        "radius": params.get("radius", 0.2),
    }

    # Add journey and stage if provided
    if journey_id is not None:
        base_params["journey_id"] = journey_id
    if stage_id is not None:
        base_params["stage_id"] = stage_id

    if model_type == "CollisionFreeSpeedModel":
        desired_speed = params.get("v0", 1.25)
        return _construct_with_fallbacks(
            jps.CollisionFreeSpeedModelAgentParameters,
            {**base_params, "desired_speed": desired_speed},
            {**base_params, "v0": desired_speed},
        )

    elif model_type == "WarpDriverModel":
        return jps.WarpDriverModelAgentParameters(
            **base_params, desired_speed=params.get("v0", 1.25)
        )

    elif model_type == "CollisionFreeSpeedModelV2":
        desired_speed = params.get("v0", 1.25)
        v2_params = base_params.copy()
        v2_params["desired_speed"] = desired_speed
        v2_params["time_gap"] = 1.0
        if global_params:
            # A key the deck omits takes the CollisionFreeSpeedModel default
            # (scenario._MODEL_BUILDERS), on its own (#757).
            v2_params["strength_neighbor_repulsion"] = getattr(
                global_params, "strength_neighbor_repulsion", 2.6
            )
            v2_params["range_neighbor_repulsion"] = getattr(
                global_params, "range_neighbor_repulsion", 0.1
            )
        v2_fallback = dict(v2_params)
        v2_fallback.pop("desired_speed", None)
        v2_fallback["v0"] = desired_speed
        return _construct_with_fallbacks(
            jps.CollisionFreeSpeedModelV2AgentParameters,
            v2_params,
            v2_fallback,
        )

    elif model_type == "GeneralizedCentrifugalForceModel":
        gcfm_params = {
            "position": position,
            "desired_speed": params.get("v0", 1.25),
            # JuPedSim's default; its wall repulsion is not scaled by mass (#868).
            "mass": getattr(global_params, "mass", 1.0) if global_params else 1.0,
            "tau": getattr(global_params, "tau", 0.5) if global_params else 0.5,
            "a_v": getattr(global_params, "a_v", 1.0) if global_params else 1.0,
            "a_min": getattr(global_params, "a_min", 0.2) if global_params else 0.2,
            "b_min": getattr(global_params, "b_min", 0.2) if global_params else 0.2,
            "b_max": getattr(global_params, "b_max", 0.4) if global_params else 0.4,
        }
        if journey_id is not None:
            gcfm_params["journey_id"] = journey_id
        if stage_id is not None:
            gcfm_params["stage_id"] = stage_id
        try:
            return jps.GeneralizedCentrifugalForceModelAgentParameters(**gcfm_params)
        except TypeError as error:
            if "unexpected keyword argument" not in str(error):
                raise
            for param_name in ("a_v", "a_min", "b_min", "b_max"):
                gcfm_params.pop(param_name, None)
            return jps.GeneralizedCentrifugalForceModelAgentParameters(**gcfm_params)

    elif model_type == "SocialForceModel":
        sfm_params = base_params.copy()
        desired_speed = params.get("v0", 1.25)
        reaction_time = getattr(global_params, "relaxation_time", 0.5)
        agent_scale = getattr(global_params, "agent_strength", 2000)
        force_distance = getattr(global_params, "agent_range", 0.08)
        obstacle_scale = _sfm_obstacle_scale(global_params)
        return _construct_with_fallbacks(
            jps.SocialForceModelAgentParameters,
            {
                **sfm_params,
                "desired_speed": desired_speed,
                "reaction_time": reaction_time,
                "agent_scale": agent_scale,
                "obstacle_scale": obstacle_scale,
                "force_distance": force_distance,
            },
            {
                **sfm_params,
                "desiredSpeed": desired_speed,
                "reactionTime": reaction_time,
                "agentScale": agent_scale,
                "obstacleScale": obstacle_scale,
                "forceDistance": force_distance,
            },
        )

    elif model_type == "AnticipationVelocityModel":
        avm_params = base_params.copy()
        avm_params["desired_speed"] = params.get("v0", 1.25)
        avm_params["time_gap"] = 1.06  # Default value
        # JuPedSim defaults; the deck keys carry the JuPedSim names (#868).
        avm_params["anticipation_time"] = getattr(
            global_params, "anticipation_time", 1.0
        )
        avm_params["reaction_time"] = getattr(global_params, "reaction_time", 0.3)
        # pyFDS-Evac choice, see AVM_WALL_BUFFER_M.
        avm_params["wall_buffer_distance"] = AVM_WALL_BUFFER_M
        return jps.AnticipationVelocityModelAgentParameters(**avm_params)

    raise ValueError(
        f"create_agent_parameters: unknown model_type {model_type!r}. "
        f"Available: {list(_AGENT_MODEL_TYPES)}"
    )


def _estimate_max_capacity(polygon, max_radius):
    """Estimate how many agents fit in a polygon: half its area over one disc.

    An engineering estimate, not a model quantity. ``distribute_by_number``
    keeps centres a radius from the edges, which the area ignores, so the
    estimate is high in thin or small areas and low in large ones. Measured
    on JuPedSim 1.4.2 over 100 seeds for 33 areas (assets, rectangles,
    triangles; #508): in the areas up to 56 m2, a count above the estimate
    is placed in at most 55% of seeds, and the estimate itself in 0% of
    seeds in a 20 x 1 m strip. In a 400 m2 area at radius 0.1 m it is 1.4%
    below the median, so a count above it is placed in 99% of seeds.
    """
    effective_radius = max(max_radius, 0.1)
    theoretical = polygon.area / (math.pi * effective_radius * effective_radius)
    return max(1, math.floor(theoretical * 0.5))


def _get_max_agent_radius(params):
    """Get max effective radius for spacing calculations.

    As ``agent_params.max_agent_radius``: the mean radius, or for a Gaussian
    radius ``min(max(mean + 3 * std, 0.1), 1.0)``, the bound every sampled
    radius is clipped to (#709).
    """
    return max_agent_radius(params)


def _by_number(polygon, count, max_radius, seed):
    """``jps.distribute_by_number`` with the spacing of agents of *max_radius*."""
    return jps.distribute_by_number(
        polygon=polygon,
        number_of_agents=count,
        distance_to_agents=2 * max_radius,
        distance_to_polygon=max_radius,
        seed=seed,
    )


def _distribute(area, dist_keys, number, capacity, max_radius, seed):
    """Seed *number* positions in *area*; a shortfall is a ``SpawnCapacityError``.

    Only JuPedSim's distribution errors mean the agents do not fit; any
    other error propagates unchanged (#702).
    """
    try:
        return _by_number(area, number, max_radius, seed)
    except _DISTRIBUTION_ERRORS as error:
        raise _unplaced_error(dist_keys, number, capacity, error) from error


_HOLE_SEGMENTS = 8
# A buffered point is a polygon inscribed in its circle; scaling the radius
# by 1 / cos(pi / (4 * segments)) puts the circle inside the polygon.
_HOLE_SCALE = 1 / math.cos(math.pi / (4 * _HOLE_SEGMENTS))


def _free_area(area, max_radius, overlapping):
    """*area* without the room around agents placed in overlapping areas (#402).

    *overlapping* holds ``(area, positions, max_radius, dist_keys)`` of the
    areas seeded before that overlap *area*. The sampler keeps *max_radius*
    from every edge, a hole's too, so a hole of radius
    ``2 * max(r, r_placed) - r`` around a placed agent keeps the two
    ``distance_to_agents`` apart. Areas that only touch need no hole: each
    agent keeps its radius from its own area's edge. Only agents whose hole
    reaches *area* cut one; *area* comes back unchanged when none does.

    Workaround: JuPedSim 1.4.2 ``distribute_by_number`` takes no agents to
    keep clear of, but measures ``distance_to_polygon`` to holes as well.
    No upstream issue yet; drop the holes once it takes placed agents.
    """
    holes = []
    for _, positions, radius, _ in overlapping:
        if not positions:
            continue
        hole = (2 * max(max_radius, radius) - max_radius) * _HOLE_SCALE
        points = shapely.points(positions)
        reaching = points[shapely.distance(area, points) < hole]
        holes.extend(shapely.buffer(reaching, hole, quad_segs=_HOLE_SEGMENTS).tolist())
    if not holes:
        return area
    return area.difference(unary_union(holes))


def _jupedsim_positions(simulation):
    """Agent positions as JuPedSim checks a new agent against, see ``_occupied``.

    Taken right before ``Simulation.iterate``: JuPedSim 1.4.2 files the
    agents for its neighbour search at the start of an iteration, before
    they move, so ``add_agent`` measures a new agent against where the
    others stood then; record each agent added since. An agent listed in
    ``removed_agents`` after the iteration is still listed and checked
    against until the next one.
    """
    return {int(agent.id): tuple(agent.position) for agent in simulation.agents()}


def _occupied(simulation, agent_radii, jupedsim_positions):
    """Positions and radii of the agents in *simulation*, for ``_crowds_agents``.

    Returns the current positions, the radii, and the positions JuPedSim
    checks against (``_jupedsim_positions``). The radius is the one
    JuPedSim holds; a model without one (the generalized centrifugal force
    model) falls back to *agent_radii*.
    """
    agents = list(simulation.agents())
    xy = np.array([agent.position for agent in agents], dtype=float).reshape(-1, 2)
    seen = [jupedsim_positions.get(int(a.id), a.position) for a in agents]
    radii = [
        getattr(agent.model, "radius", None) or agent_radii.get(int(agent.id), 0.2)
        for agent in agents
    ]
    seen_xy = np.array(seen, dtype=float).reshape(-1, 2)
    return xy, np.array(radii, dtype=float), seen_xy


# Workaround: JuPedSim 1.4.2 spends an agent id on every refused
# ``add_agent``, and refuses an agent at a distance d from another when
# d <= r + r_other (collision-free speed models, anticipation velocity
# model) or d <= r (social force model, r of the agent added), d measured
# to where the other stood at the start of the last iteration. A flow
# candidate it refuses is still handed to ``add_agent``, so that the ids,
# and the runs, stay as they were. The pool keeps candidates the largest
# radius away from their area's boundary, so the wall check does not
# refuse them. The generalized centrifugal force model compares ellipses
# that depend on each agent's speed and orientation; it is not mirrored,
# so its runs can number agents differently. No upstream issue; drop the
# exception once ``add_agent`` takes a spacing, or spends no id on a
# refusal (``test_flow_spawn_spacing.py`` pins these facts).
_CONTACT_RADIUS_SUM = frozenset(
    {
        "CollisionFreeSpeedModel",
        "CollisionFreeSpeedModelV2",
        "AnticipationVelocityModel",
    }
)
_CONTACT_OWN_RADIUS = frozenset({"SocialForceModel"})


def _gaps(position, xy):
    """Distances from *position* to *xy*, computed as JuPedSim's ``Point::Norm``."""
    dx, dy = position[0] - xy[:, 0], position[1] - xy[:, 1]
    return np.sqrt(dx * dx + dy * dy)


def _refused_by_model(model_type, radius, gaps, radii):
    """Whether JuPedSim 1.4.2 refuses an agent of *radius* at *gaps*."""
    if model_type in _CONTACT_RADIUS_SUM:
        return bool(np.any(gaps <= radius + radii))
    if model_type in _CONTACT_OWN_RADIUS:
        return bool(np.any(gaps <= radius))
    return False


def _crowds_agents(model_type, agent_parameters, max_radius, occupied):
    """Whether ``add_agent`` would take a flow agent closer than the spacing (#710).

    As for overlapping spawn areas (#402), two agents keep twice the larger
    radius apart: *max_radius* is the flow distribution's bound, *occupied*
    comes from ``_occupied``. A candidate that the model refuses anyway is
    left to ``add_agent``, see ``_CONTACT_RADIUS_SUM``.
    """
    xy, radii, seen_xy = occupied
    position = agent_parameters.position
    if np.all(_gaps(position, xy) >= 2 * np.maximum(max_radius, radii)):
        return False
    radius = getattr(agent_parameters, "radius", max_radius)
    return not _refused_by_model(model_type, radius, _gaps(position, seen_xy), radii)


# Workaround: JuPedSim 1.4.2 ``add_agent`` raises a plain ``RuntimeError``
# for every failure, so a refused position is told from a configuration
# error (unknown stage or journey, radius out of range) by its message
# only. No upstream issue; drop the matching once ``add_agent`` raises a
# distinct type for a refused position (``test_flow_spawn_errors.py``
# pins the messages).
_REFUSED_TOO_CLOSE = re.compile(
    r"Model constraint violation: Agent \(.*\) too close to "
    r"(agent \(|geometry boundaries)"
)
_REFUSED_OUTSIDE = re.compile(r"Agent \(.*\) not inside walkable area")


def _refuses_position(error: RuntimeError) -> bool:
    """Whether JuPedSim 1.4.2 refused ``add_agent`` for the position alone (#753)."""
    message = str(error)
    return bool(
        _REFUSED_TOO_CLOSE.match(message) or _REFUSED_OUTSIDE.fullmatch(message)
    )


def _seatable_parts(free, max_radius):
    """The parts of *free* that can seat an agent, in a stable order.

    Holes that touch cut off pockets and slivers no centre fits in; those
    are dropped. ``distribute_by_number`` takes one ``Polygon`` at a time.
    """
    parts = [
        part
        for part in getattr(free, "geoms", [free])
        if isinstance(part, Polygon) and not part.buffer(-max_radius).is_empty
    ]
    return sorted(parts, key=lambda part: part.bounds)


def _shares(number, capacities):
    """Split *number* in proportion to *capacities*, largest remainder first."""
    total = sum(capacities)
    exact = [number * c / total for c in capacities]
    shares = [math.floor(x) for x in exact]
    by_remainder = sorted(range(len(exact)), key=lambda i: (shares[i] - exact[i], i))
    for i in by_remainder[: number - sum(shares)]:
        shares[i] += 1
    return shares


def _seated(part, count, max_radius, seed):
    """``distribute_by_number`` in *part*; None when it cannot seat *count*."""
    try:
        return _by_number(part, count, max_radius, seed)
    except _DISTRIBUTION_ERRORS:
        return None


def _seat_bound(part, max_radius):
    """More agents than *part* can ever seat: their disks would not fit.

    Every centre keeps *max_radius* from the edges and twice that from
    the others, so the disks of radius *max_radius* lie in *part* apart.
    """
    return math.floor(part.area / (math.pi * max_radius * max_radius))


_SEATED_COUNT = re.compile(r"Only (\d+) of (\d+) ")


def _seated_before_failure(error) -> int | None:
    """How many agents a failed ``distribute_by_number`` call had seated.

    Workaround: JuPedSim 1.4.2's ``AgentNumberError`` gives the count only
    in its message, "Only K of N  could be placed." No upstream issue
    yet; drop this once the error carries the count or a call returns the
    positions it placed. None when the message does not match.
    """
    match = _SEATED_COUNT.search(str(getattr(error, "message", error)))
    return int(match.group(1)) if match else None


def _most_that_fit(part, wanted, max_radius, seed):
    """Positions for as many of *wanted* agents as the sampler seats in *part*.

    With one seed the sampler accepts the same positions in the same order
    whatever the count, so the count it seats is a prefix length; counts
    above ``_seat_bound`` are not tried. A call that cannot seat *wanted*
    says how many it seated, and a second call for that many returns them
    (#436). Without that count a search over the prefix length finds it.
    """
    wanted = min(wanted, _seat_bound(part, max_radius))
    if wanted <= 0:
        return []
    try:
        return _by_number(part, wanted, max_radius, seed)
    except _DISTRIBUTION_ERRORS as error:
        seated = _seated_before_failure(error)
    if seated is not None and seated < wanted:
        best = _seated(part, seated, max_radius, seed) if seated > 0 else []
        if best is not None:
            return best
    low, high, best = 0, wanted - 1, []
    while low < high:
        count = (low + high + 1) // 2
        positions = _seated(part, count, max_radius, seed)
        if positions is None:
            high = count - 1
        else:
            low, best = count, positions
    return best


def _distribute_in_parts(
    parts, dist_keys, number, capacity, max_radius, seed, at_most=False
):
    """Seed *number* agents across the separate *parts* of one free area.

    Agents of two parts need no hole between them: each keeps *max_radius*
    from its own part's edge. Each part takes a share in proportion to its
    capacity estimate; what a part cannot seat goes to the next, smallest
    part first, and a remainder after the largest goes back to the parts
    that seated all they were asked for. A part that seated fewer is full
    under its seed and is not asked again. A remainder those parts cannot
    hold raises without asking them; with *at_most*, the positions found
    are returned instead.
    """
    capacities = [_estimate_max_capacity(part, max_radius) for part in parts]
    order = sorted(range(len(parts)), key=lambda i: capacities[i])
    shares = _shares(number, capacities)
    seeds = [
        seed
        if rank == 0
        else distribution_seed(seed, f"part {rank}", PURPOSE_POSITIONS)
        for rank in range(len(parts))
    ]
    seated: list = [[] for _ in parts]
    with_room = []
    for rank, i in enumerate(order):
        placed = sum(len(seated[j]) for j in order[:rank])
        wanted = number - placed - sum(shares[j] for j in order[rank + 1 :])
        seated[i] = _most_that_fit(parts[i], wanted, max_radius, seeds[rank])
        if len(seated[i]) == wanted:
            with_room.append((rank, i))
    missing = number - sum(len(positions) for positions in seated)
    room = sum(_seat_bound(parts[i], max_radius) - len(seated[i]) for _, i in with_room)
    for rank, i in with_room if missing <= room else []:
        if missing == 0:
            break
        more = _most_that_fit(
            parts[i], len(seated[i]) + missing, max_radius, seeds[rank]
        )
        missing -= max(len(more) - len(seated[i]), 0)
        seated[i] = max(seated[i], more, key=len)
    positions = [position for part in seated for position in part]
    if len(positions) < number and not at_most:
        raise _unplaced_error(
            dist_keys,
            number,
            capacity,
            f"only {len(positions)} fit in the {len(parts)} parts left free",
        )
    return positions


def _distribute_beside(
    area, dist_keys, number, capacity, max_radius, seed, placed, at_most=False
):
    """``_distribute`` in the part of *area* that the *placed* agents leave free.

    *placed* holds ``(area, positions, max_radius, dist_keys)`` of every
    area seeded so far; the positions placed here are appended to it.
    Without a placed agent in reach, *area* is seeded as it stands. A free
    area cut into pieces is seeded piece by piece (``_distribute_in_parts``).

    The order differs between the set-ups. Without journeys, distributions
    over the same polygon are seeded together at the first one's turn
    (``_seed_shared_areas``): A, B, A seeds both A before B. With journeys
    each distribution is seeded on its own in deck order, so the second A
    is seeded around the first A and B.

    With *at_most*, *number* is an upper bound: as many agents as the
    sampler seats up to it are placed, and none when nothing is free.
    """
    overlapping = [entry for entry in placed if area.intersection(entry[0]).area > 0]
    free = _free_area(area, max_radius, overlapping)
    parts = [free] if free is area else _seatable_parts(free, max_radius)
    if not parts and at_most:
        positions = []
        placed.append((area, positions, max_radius, dist_keys))
        return positions
    if not parts:
        others = ", ".join(f"'{key}'" for *_, keys in overlapping for key in keys)
        raise _unplaced_error(
            dist_keys, number, capacity, f"agents of {others} leave no free area"
        )
    if len(parts) == 1 and at_most:
        positions = _most_that_fit(parts[0], number, max_radius, seed)
    elif len(parts) == 1:
        positions = _distribute(parts[0], dist_keys, number, capacity, max_radius, seed)
    else:
        positions = _distribute_in_parts(
            parts, dist_keys, number, capacity, max_radius, seed, at_most
        )
    placed.append((area, positions, max_radius, dist_keys))
    return positions


def _seed_shared_areas(spawn_distributions, seed):
    """Place agents once per distinct spawn area, then hand out the positions.

    A deck that gives one room several agent profiles -- familiarity classes,
    say -- writes one distribution per profile over the same polygon. Seeding
    those one after another lets an agent of one profile land within a body
    width of another's, which operational models with a hard contact constraint
    reject when the agent is added. Seeding the polygon once, for everybody who
    starts in it, keeps the spacing that ``distance_to_agents`` promises.
    An area that overlaps one seeded before it is seeded around the agents
    already there (#402).
    """
    positions_by_index: dict = {}
    placed: list = []
    groups = _shared_areas(spawn_distributions)
    for members in groups:
        exact = [m for m in members if not _upper_bound(m["params"])]
        if exact:
            _seed_members(exact, members, seed, placed, positions_by_index, False)
    for members in groups:
        fill = [m for m in members if _upper_bound(m["params"])]
        if fill:
            fill_only = len(fill) == len(members)
            _seed_members(fill, members, seed, placed, positions_by_index, fill_only)
    return positions_by_index


def _seed_members(group, members, seed, placed, positions_by_index, fill_only):
    """Seed the exact or the fill-mode *group* of one shared spawn area.

    All exact counts are seeded before any fill mode, so a fill mode takes
    only what they leave (#436): the exact members of an area with the
    area's ``positions`` and ``shuffle`` streams, as before, then its fill
    members around them with ``fill_positions`` and ``fill_shuffle``, or
    with the area's own streams when the area has no exact member. A fill
    member takes up to its count of what the sampler seats, in deck order.
    """
    area = members[0]["area"]
    area_key = members[0]["dist_key"]
    at_most = _upper_bound(group[0]["params"])
    with_area_streams = not at_most or fill_only
    max_radius = max(_get_max_agent_radius(m["params"]) for m in members)
    total, capacity = _checked_shared_area(group)
    positions = _distribute_beside(
        area,
        [m["dist_key"] for m in group],
        total,
        capacity,
        max_radius,
        distribution_seed(
            seed,
            area_key,
            PURPOSE_POSITIONS if with_area_streams else PURPOSE_FILL_POSITIONS,
        ),
        placed,
        at_most=at_most,
    )
    # Shuffle so the profiles interleave across the room instead of one
    # taking whichever corner the sampler happened to fill first.
    random.Random(
        distribution_seed(
            seed,
            area_key,
            PURPOSE_SHUFFLE if with_area_streams else PURPOSE_FILL_SHUFFLE,
        )
    ).shuffle(positions)
    taken = 0
    for member in group:
        count = min(
            _initial_spawn_count(member["params"], area), len(positions) - taken
        )
        positions_by_index[member["index"]] = positions[taken : taken + count]
        taken += count


def _seed_journey_areas(spawns, seed):
    """Positions of each spawn area of the set-up with journeys, by key.

    Each area is seeded on its own, around the agents of the areas seeded
    before it (#402): the exact counts first, in deck order, then the fill
    modes, so that a fill mode listed first takes only what the exact
    counts leave (#436).
    """
    placed = []
    positions = {}
    for dist_key in sorted(spawns, key=lambda key: _upper_bound(spawns[key]["params"])):
        area, params = spawns[dist_key]["area"], spawns[dist_key]["params"]
        count, capacity = _checked_shared_area(
            [{"area": area, "params": params, "dist_key": dist_key}]
        )
        positions[dist_key] = _distribute_beside(
            area,
            [dist_key],
            count,
            capacity,
            _get_max_agent_radius(params),
            distribution_seed(seed, dist_key, PURPOSE_POSITIONS),
            placed,
            at_most=_upper_bound(params),
        )
    return positions


def _shared_areas(spawns):
    """*spawns* grouped by area: the set-up without journeys seeds each once."""
    by_area: dict = {}
    for spawn in spawns:
        by_area.setdefault(spawn["area"].wkt, []).append(spawn)
    return list(by_area.values())


def _checked_shared_area(members):
    """Total count and capacity of one spawn area; over-full raises.

    The count of a fill mode is an upper bound (#436): it is in the total
    but not in the count checked against the capacity.
    """
    counts = [_initial_spawn_count(m["params"], m["area"]) for m in members]
    exact = [not _upper_bound(m["params"]) for m in members]
    required = sum(c for c, e in zip(counts, exact) if e)
    max_radius = max(_get_max_agent_radius(m["params"]) for m in members)
    capacity = _estimate_max_capacity(members[0]["area"], max_radius)
    if required > capacity:
        keys = [m["dist_key"] for m, e in zip(members, exact) if e]
        raise _capacity_error(keys, required, capacity)
    return sum(counts), capacity


_FILL_MODES = ("fill_area", "until_full")
"""The ``distribution_mode`` values whose count at the start is an upper bound."""


def _upper_bound(params) -> bool:
    """Whether a distribution places as many agents as fit up to its count (#436).

    ``fill_area`` and ``until_full`` do, at the start; a flow schedule's
    ``initial_number`` is exact.
    """
    return params.get("distribution_mode") in _FILL_MODES and not (
        _normalized_flow_schedule(params)
    )


def _report_fill(fill_placement, dist_key, params, area, placed) -> None:
    """Record and print how many agents a fill mode placed of its upper bound."""
    if not _upper_bound(params):
        return
    bound = _initial_spawn_count(params, area)
    fill_placement[dist_key] = {"placed": placed, "upper_bound": bound}
    print(
        f"Distribution '{dist_key}': {params['distribution_mode']} placed "
        f"{placed} of at most {bound} agents"
    )


def _places_at_start(params) -> bool:
    """Whether a distribution places agents at the start of the run.

    Not with flow spawning, with a schedule without initial agents, or
    with a ``number`` of 0 by number: the set-up places nobody there then.
    """
    mode, requested = _get_distribution_mode_and_count(params)
    flow_schedule = _normalized_flow_schedule(params)
    if flow_schedule:
        return int(params.get("initial_number") or 0) > 0
    if params.get("use_flow_spawning", False):
        return False
    return bool(mode != "by_number" or requested > 0)


def _initial_spawn_count(params, area) -> int:
    """Agents a distribution places at the start in *area*, its clipped spawn area.

    The count both set-up paths place and check against the capacity:
    ``initial_number`` beside a flow schedule; else, by percentage, that
    share of the capacity estimate of *area* (#436); else ``number``.
    0 when the distribution places nobody at the start.
    """
    if not _places_at_start(params):
        return 0
    if _normalized_flow_schedule(params):
        return int(params.get("initial_number") or 0)
    if _get_distribution_mode_and_count(params)[0] == "by_percentage":
        return _percentage_count(params, area)
    return int(params.get("number", 0))


def _initial_number(params, flow_schedule, requested: int) -> int:
    """Agents placed at the start: ``initial_number`` beside a schedule, else *requested*.

    ``initial_number`` is not read without a schedule (#390).
    """
    if flow_schedule:
        return int(params.get("initial_number") or 0)
    return requested


def _percentage_count(params, area) -> int:
    """Agents that fill *area* to the distribution's ``percentage`` (#436).

    floor(capacity estimate x percentage / 100), at least 1, with the
    estimate of ``_estimate_max_capacity`` at the distribution's largest
    radius. ``number`` is not read.
    """
    capacity = _estimate_max_capacity(area, _get_max_agent_radius(params))
    return max(1, int(capacity * _get_distribution_percentage(params) / 100))


def _percentage_spawn_count(
    data, dist_id, walkable_polygon, global_parameters=None
) -> int | None:
    """Agents the run places for *dist_id* by percentage, None in other modes.

    The count of the ``Scenario`` views (#436), from the parameters and
    the clipped area the run reads, for agents placed at the start or by
    ``use_flow_spawning``; a flow schedule counts its windows instead.
    0 when the run places nobody there.
    """
    dist = data["distributions"][dist_id]
    raw = parameters_as_dict(dist.get("parameters")) or {}
    # Read before converting anything, so that the views of a deck in
    # other modes do not stop on a value only the run reads.
    if raw.get("distribution_mode") not in _PERCENTAGE_MODES or raw.get(
        "flow_schedule"
    ):
        return None
    spawn_defaults = _deck_spawn_defaults(global_parameters)
    params = _distribution_params(dist_id, dist, spawn_defaults, False)
    coords = dist.get("coordinates")
    if _uses_fallback(data):
        if not isinstance(coords, list) or len(coords) < 3:
            return 0
        area = _clip_spawn_area(Polygon(coords), walkable_polygon)
    else:
        try:
            area = _journey_spawn_area(coords, walkable_polygon)
        except _INVALID_SPAWN_POLYGON:
            return 0
    return 0 if area.is_empty else _percentage_count(params, area)


def _schedule_window(entry, dist_key, dt) -> tuple[float, float]:
    """Start and end of one scheduled window, as written (#390).

    The run adds at most one agent of a window per time step *dt*, at
    evenly spaced times; a window shorter than ``number`` steps could not
    add them all before it ends, and raises ``ValueError``.
    """
    start = entry["flow_start_time"]
    end = entry["flow_end_time"]
    number = entry["number"]
    if number * dt > end - start + 1e-9:
        raise SpawnConfigError(
            f"Distribution '{dist_key}': flow_schedule window [{start:g}, {end:g}] s "
            f"is too short for {number} agents: the run adds at most one agent "
            f"of a window per {dt:g} s step, so it must last at least "
            f"{number * dt:g} s."
        )
    return start, end


def _check_flow_rate(dist_key, n_agents, duration, capacity) -> None:
    """Refuse a flow that adds more agents per second than the area holds."""
    rate = n_agents / duration
    if rate > capacity:
        raise SpawnConfigError(
            f"Distribution '{dist_key}': flow rate of {rate:.1f} agents/s "
            f"exceeds area capacity of {capacity} agents. "
            f"Reduce the number of agents ({n_agents}) or increase "
            f"the flow duration ({duration:g}s)."
        )


RUN_TIME_STEP_S = DEFAULT_DT_S
"""The time step of a deck that sets no ``simulationParams.dt``."""


def _deck_dt(global_parameters) -> float:
    """The deck's ``dt`` for the flow-window check, or the default.

    A bad ``dt`` is reported by its own rule (``dt_issue``), not here.
    """
    try:
        return dt_from_params(vars(global_parameters))
    except (TypeError, ValueError):
        return RUN_TIME_STEP_S


def _flows(params) -> bool:
    """Whether a distribution adds agents over time."""
    return bool(_normalized_flow_schedule(params) or params.get("use_flow_spawning"))


def _check_flows(dist_key, params, area, dt=RUN_TIME_STEP_S) -> None:
    """Raise the run's errors for the flow spawning of one area, placing nothing.

    The windows of a flow schedule, or the one window of
    ``use_flow_spawning``, with their counts, as the set-up checks them
    (#390), for ``--export-only``.
    """
    capacity = _estimate_max_capacity(area, _get_max_agent_radius(params))
    for entry in _normalized_flow_schedule(params):
        start, end = _schedule_window(entry, dist_key, dt)
        _check_flow_rate(dist_key, entry["number"], end - start, capacity)
    if _normalized_flow_schedule(params) or not params.get("use_flow_spawning"):
        return
    mode, requested = _get_distribution_mode_and_count(params)
    n_agents = requested if mode == "by_number" else _percentage_count(params, area)
    if n_agents <= 0:
        return
    start = max(0, params.get("flow_start_time", 0))
    end = max(start + 0.1, params.get("flow_end_time", 10))
    _check_flow_rate(dist_key, n_agents, end - start, capacity)


def _uses_fallback(data) -> bool:
    """Whether the set-up without journeys places the agents."""
    no_routes = not data.get("journeys") and not data.get("transitions")
    return not data.get("distributions") or no_routes


def _places_agents(journey: dict, distributions) -> bool:
    """Whether set-up puts agents on *journey*: it lists a deck distribution
    and a stage that is not a distribution."""
    stages = journey.get("stages") or []
    starts = _distribution_stage_keys(stages, distributions)
    return bool(starts) and any(stage not in distributions for stage in stages)


def check_journey_transitions(data) -> None:
    """Raise for an agents' journey that no entry in ``transitions`` names (#504).

    An agent on a journey is steered along that journey's transitions
    only; journey stages alone give it no route, and it stands still
    until the time limit. Only journeys that place agents are checked: a
    deck distribution among their stages and a stage to walk to. Other
    journeys leave their agents to the nearest-exit set-up, and a deck the
    fallback set-up places does not use its journeys at all.
    """
    if _uses_fallback(data):
        return
    named = {
        tr.get("journey_id")
        for tr in data.get("transitions") or []
        if isinstance(tr, dict)
    }
    missing = [
        journey.get("id")
        for journey in data.get("journeys") or []
        if isinstance(journey, dict)
        and journey.get("id") not in named
        and _places_agents(journey, data.get("distributions") or {})
    ]
    if not missing:
        return
    hint = (
        "; or set 'journeys' to [] to use the editor's 'journeys_v2'"
        if data.get("journeys_v2")
        else ""
    )
    raise ValueError(
        f"Journey(s) {', '.join(repr(j) for j in missing)} list stages but no "
        "entry in 'transitions' names them, so their agents would never move: "
        f"add the transitions between their stages with that journey_id{hint}."
    )


def _check_spawn_capacity(data, walkable_polygon, global_parameters=None) -> None:
    """Raise the run's ``SpawnCapacityError`` for an over-full spawn area (#508).

    The run's check before placement, without JuPedSim, built from the same
    parameters, areas, counts and grouping as the set-up. Nothing is placed,
    so a count within the estimate that JuPedSim cannot place is found by
    the run only.
    """
    if not _uses_fallback(data):
        geometry, params = _process_distributions(
            data, global_parameters, premovement_default=False
        )
        for key, coords in geometry.items():
            try:
                area = _journey_spawn_area(coords, walkable_polygon)
            except _INVALID_SPAWN_POLYGON:
                # The run warns and skips a distribution it cannot process.
                continue
            if area.is_empty:
                continue
            _check_flows(key, params[key], area, _deck_dt(global_parameters))
            if _places_at_start(params[key]):
                _checked_shared_area(
                    [{"area": area, "params": params[key], "dist_key": key}]
                )
        return
    spawn_defaults = _deck_spawn_defaults(global_parameters)
    areas, params, keys = _fallback_spawn_areas(
        data, walkable_polygon, spawn_defaults, premovement_default=False
    )
    spawns = []
    for area, p, k in zip(areas, params, keys):
        if not _places_at_start(p) and not _flows(p):
            continue
        clipped = _clip_spawn_area(area, walkable_polygon)
        if clipped.is_empty:
            continue
        _check_flows(k, p, clipped, _deck_dt(global_parameters))
        if _places_at_start(p):
            spawns.append({"area": clipped, "params": p, "dist_key": k})
    for members in _shared_areas(spawns):
        _checked_shared_area(members)


_PERCENTAGE_MODES = ("by_percentage", "fill_area", "until_full")
"""The ``distribution_mode`` values that fill a share of the spawn area."""


def _get_distribution_mode_and_count(params):
    """Get distribution mode and agent count based on distribution_mode parameter.

    Returns:
        tuple: (distribution_mode, number_of_agents)
            - distribution_mode: 'by_number' or 'by_percentage'
            - number_of_agents: 0 for percentage mode, actual count for by_number
    """
    mode = params.get("distribution_mode", "by_number")
    if mode == "by_number":
        number = int(params.get("number", 0))
        return mode, max(0, number)
    elif mode in _PERCENTAGE_MODES:
        return "by_percentage", 0
    else:
        number = int(params.get("number", 0))
        return "by_number", max(0, number)


def _get_distribution_percentage(params):
    """Return clamped distribution density percentage for by_percentage mode."""
    mode = params.get("distribution_mode", "by_number")
    default_percentage = 100 if mode in {"fill_area", "until_full"} else 50
    raw_percentage = params.get("percentage", default_percentage)
    try:
        percentage = int(float(raw_percentage))
    except (TypeError, ValueError):
        percentage = default_percentage
    return max(1, min(100, percentage))


def _sample_agent_values(params, n_agents, rng):
    """Sample per-agent radius and v0 values based on distribution settings."""
    mean_radius = params.get("radius", 0.2)
    mean_v0 = params.get("v0", 1.25)

    if params.get("radius_distribution") == "gaussian" and params.get("radius_std"):
        # Clipped to the spacing bound, not redrawn: the stream keeps its
        # n draws, so every in-bound radius and every v0 stays the same (#709).
        radii = rng.normal(mean_radius, params["radius_std"], n_agents).clip(
            SAMPLED_RADIUS_MIN_M, _get_max_agent_radius(params)
        )
    else:
        radii = np.full(n_agents, mean_radius)

    if params.get("v0_distribution") == "gaussian" and params.get("v0_std"):
        v0s = rng.normal(mean_v0, params["v0_std"], n_agents).clip(0.1, 5.0)
    else:
        v0s = np.full(n_agents, mean_v0)

    return radii, v0s


def _normalize_speed_factor(value: Any) -> float:
    """Normalize checkpoint speed factor to the supported interval [0, 3]."""
    try:
        speed_factor = float(value)
    except (TypeError, ValueError):
        return 1.0
    if not np.isfinite(speed_factor) or speed_factor < 0.0:
        return 1.0
    return min(speed_factor, 3.0)


def _schedule_time(exit_id: str, exit_data: dict, key: str) -> float | None:
    """Return one schedule time of an exit, or None when it is not set."""
    value = exit_data.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"Exit {exit_id!r}: {key} must be a number, got {value!r}")
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"Exit {exit_id!r}: {key} must be finite and >= 0")
    return float(value)


def _exit_schedule(exit_id: str, exit_data: dict) -> dict[str, float | None]:
    """Return the exit's schedule: open while open_from_s <= t < closed_after_s."""
    open_from = _schedule_time(exit_id, exit_data, "open_from_s")
    closed_after = _schedule_time(exit_id, exit_data, "closed_after_s")
    if None not in (open_from, closed_after) and closed_after <= open_from:
        raise ValueError(
            f"Exit {exit_id!r}: closed_after_s must be greater than open_from_s"
        )
    return {"open_from_s": open_from, "closed_after_s": closed_after}


def _normalize_bool(value: Any) -> bool:
    """Normalize booleans from JSON-like payloads."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "1", "yes", "on"}:
            return True
        if normalized in {"false", "0", "no", "off", ""}:
            return False
    return bool(value)


def _normalize_checkpoint_mode(
    waiting_time: Any,
    enable_throughput_throttling: Any,
    speed_factor: Any,
) -> tuple[float, bool, float]:
    """Enforce mutually exclusive checkpoint behavior modes."""
    try:
        normalized_waiting_time = float(waiting_time)
    except (TypeError, ValueError):
        normalized_waiting_time = 0.0
    if not np.isfinite(normalized_waiting_time) or normalized_waiting_time < 0.0:
        normalized_waiting_time = 0.0

    normalized_throughput = _normalize_bool(enable_throughput_throttling)
    normalized_speed_factor = _normalize_speed_factor(speed_factor)

    if normalized_waiting_time > 0.0:
        normalized_throughput = False
        normalized_speed_factor = 1.0
    elif normalized_throughput:
        normalized_waiting_time = 0.0
        normalized_speed_factor = 1.0
    elif abs(normalized_speed_factor - 1.0) > 1e-9:
        normalized_waiting_time = 0.0
        normalized_throughput = False

    return normalized_waiting_time, normalized_throughput, normalized_speed_factor


def _normalize_variant_weights(
    distribution_journeys: list[dict[str, Any]],
) -> tuple[list[float], float]:
    """Return non-negative variant weights and a strictly positive total."""
    weights: list[float] = []
    for variant_info in distribution_journeys:
        raw_percentage = variant_info.get("variant_data", {}).get("percentage", 0.0)
        try:
            weight = float(raw_percentage)
        except (TypeError, ValueError):
            weight = 0.0
        if not np.isfinite(weight) or weight < 0.0:
            weight = 0.0
        weights.append(weight)

    total_weight = float(sum(weights))
    if total_weight <= 0.0 and weights:
        # If all configured weights are zero/invalid, spread agents uniformly.
        weights = [1.0] * len(weights)
        total_weight = float(len(weights))
    return weights, total_weight


def _largest_polygon(geometry):
    """Return the largest polygon from a geometry container."""
    if geometry is None or geometry.is_empty:
        return None
    if geometry.geom_type == "Polygon":
        return geometry
    if geometry.geom_type == "MultiPolygon":
        geoms = list(getattr(geometry, "geoms", []))
        return max(geoms, key=lambda g: g.area) if geoms else None
    if geometry.geom_type == "GeometryCollection":
        polygons = [
            g
            for g in getattr(geometry, "geoms", [])
            if getattr(g, "geom_type", "") in {"Polygon", "MultiPolygon"}
        ]
        if not polygons:
            return None
        flattened = []
        for poly in polygons:
            if poly.geom_type == "Polygon":
                flattened.append(poly)
            else:
                flattened.extend(list(getattr(poly, "geoms", [])))
        return max(flattened, key=lambda g: g.area) if flattened else None
    return None


def _pick_initial_stage_target(
    stage_cfg: dict[str, Any],
    current_position: tuple[float, float] | None,
    rng,
    agent_radius: float,
):
    """Pick a random point inside the stage polygon with interior clearance.

    The clearance is at least 0.25 m, deeper than ``pick_stage_target``
    asks of later stages; it is kept so seeded first targets do not move.
    """
    polygon = (stage_cfg or {}).get("polygon")
    if polygon is None:
        return None

    target_clearance = max(0.05, float(agent_radius) * 0.8, 0.25)
    return _random_point_in_polygon(polygon, rng, min_clearance=target_clearance)


def build_agent_path_state(
    variant_data: dict[str, Any],
    journey_key: str | None,
    transitions: list[dict[str, Any]],
    direct_steering_info: dict[str, dict[str, Any]],
    waypoint_routing: dict[str, Any] | None,
    seed: int,
    agent_id: int,
    initial_position: tuple[float, float] | None = None,
    agent_radius: float = 0.2,
    spawn_origin: str | None = None,
    *,
    spawn_key: SpawnKey | None = None,
) -> dict[str, Any] | None:
    """Build DS routing state as origin->weighted-next mapping.

    ``spawn_origin`` is the distribution the agent was actually placed in.
    Without it the first distribution of the journey is used for every agent,
    which routes the whole population from one spawn area.

    ``spawn_key`` is the agent's ``(origin, n)`` spawn key; every draw is then
    seeded from it and the run *seed*. Without it the draws are seeded from
    *agent_id* as before, which the engine no longer does.
    """
    if not direct_steering_info:
        return None

    outgoing: dict[str, list[str]] = {}

    def _append_edge(origin: str, target: str) -> None:
        targets = outgoing.setdefault(origin, [])
        if target not in targets:
            targets.append(target)

    # Build outgoing edges from the variant's resolved stages first.
    full_stages = variant_data.get("stages", []) or variant_data.get(
        "actual_stages", []
    )
    # A resolved variant lists its stages in path order, but a journey that was
    # never split lists every stage flat.  Consecutive entries are therefore
    # only an edge when the journey also declares that transition; otherwise
    # they invent edges that shadow the real transitions below.
    declared_pairs = {
        (transition.get("from"), transition.get("to"))
        for transition in transitions
        if not journey_key or transition.get("journey_id") == journey_key
    }
    variant_edges: set = set()
    for idx in range(len(full_stages) - 1):
        from_stage = full_stages[idx]
        to_stage = full_stages[idx + 1]
        if not (isinstance(from_stage, str) and isinstance(to_stage, str)):
            continue
        if (from_stage, to_stage) not in declared_pairs:
            continue
        _append_edge(from_stage, to_stage)
        variant_edges.add(from_stage)

    # Add journey transitions only for stages NOT already covered by the variant.
    # This preserves cyclic edges and continuity while preventing re-randomization
    # at routing split points where the variant has already resolved the choice.
    if journey_key:
        for transition in transitions:
            if transition.get("journey_id") != journey_key:
                continue
            from_stage = transition.get("from")
            to_stage = transition.get("to")
            if isinstance(from_stage, str) and isinstance(to_stage, str):
                if from_stage not in variant_edges:
                    _append_edge(from_stage, to_stage)

    if not outgoing:
        return None

    path_choices: dict[str, list[tuple[str, float]]] = {}
    routing_for_journey = waypoint_routing if isinstance(waypoint_routing, dict) else {}
    for origin, targets in outgoing.items():
        configured = None
        if journey_key:
            configured = (
                routing_for_journey.get(origin, {})
                .get(journey_key, {})
                .get("destinations", [])
            )

        choices: list[tuple[str, float]] = []
        if configured:
            for dest in configured:
                target = dest.get("target")
                pct = float(dest.get("percentage", 0.0))
                if (
                    isinstance(target, str)
                    and target in targets
                    and target in direct_steering_info
                    and pct > 0
                ):
                    choices.append((target, pct))
        if not choices:
            ds_targets = [
                target for target in targets if target in direct_steering_info
            ]
            if len(ds_targets) == 1:
                choices = [(ds_targets[0], 100.0)]
            elif len(ds_targets) > 1:
                uniform_pct = 100.0 / len(ds_targets)
                choices = [(target, uniform_pct) for target in ds_targets]

        if choices:
            path_choices[origin] = choices

    if not path_choices:
        return None

    distribution_stages = variant_data.get("distribution_stages", [])
    # Prefer the spawn area this agent was placed in; fall back to the first
    # distribution of the journey only when the caller cannot name one, which
    # is correct for the single-distribution scenarios that predate this.
    start_origin = spawn_origin if spawn_origin in path_choices else None
    if start_origin is None:
        start_origin = next(
            (stage for stage in distribution_stages if stage in path_choices), None
        )
    if start_origin is None:
        start_origin = next(
            (
                stage
                for stage in variant_data.get("actual_stages", [])
                if isinstance(stage, str) and stage in path_choices
            ),
            None,
        )
    if start_origin is None:
        return None

    start_choices = path_choices.get(start_origin, [])
    if not start_choices:
        return None
    if spawn_key is None:
        chooser_rng = random.Random(int(seed) + int(agent_id) * 9973)
    else:
        chooser_rng = agent_rng(seed, spawn_key, PURPOSE_PATH_CHOICE)
    total = sum(max(0.0, float(weight)) for _, weight in start_choices)
    if total <= 0:
        current_target_stage = start_choices[0][0]
    else:
        pick = chooser_rng.random() * total
        running = 0.0
        current_target_stage = start_choices[-1][0]
        for stage_key, weight in start_choices:
            running += max(0.0, float(weight))
            if pick <= running:
                current_target_stage = stage_key
                break

    stage_configs: dict[str, dict[str, Any]] = {}
    for stage_key, info in direct_steering_info.items():
        stage_configs[stage_key] = {
            "polygon": info.get("polygon"),
            "stage_type": info.get("stage_type", "checkpoint"),
            "waiting_time": float(info.get("waiting_time", 0.0)),
            "waiting_time_distribution": info.get(
                "waiting_time_distribution", "constant"
            ),
            "waiting_time_std": float(info.get("waiting_time_std", 1.0)),
            "enable_throughput_throttling": bool(
                info.get("enable_throughput_throttling", False)
            ),
            "max_throughput": float(info.get("max_throughput", 1.0)),
            "speed_factor": _normalize_speed_factor(info.get("speed_factor", 1.0)),
        }

    if spawn_key is None:
        seeds = {"base_seed": int(seed) + int(agent_id) * 9973}
        target_rng = np.random.RandomState(seeds["base_seed"])
    else:
        seeds = steering_seeds(seed, spawn_key)
        target_rng = agent_rng(seed, spawn_key, PURPOSE_TARGET)
    target = _pick_initial_stage_target(
        stage_configs.get(current_target_stage, {}),
        initial_position,
        target_rng,
        float(agent_radius),
    )

    from .route_graph import allocated_exit

    exits = {k for k, cfg in stage_configs.items() if cfg["stage_type"] == "exit"}
    return {
        "mode": "path",
        "path_choices": path_choices,
        "allocated_exit": allocated_exit(start_origin, path_choices, exits),
        "stage_configs": stage_configs,
        "current_origin": start_origin,
        "current_target_stage": current_target_stage,
        "target": target,
        "target_assigned": False,
        "state": "to_target",
        "wait_until": None,
        "step_index": 0,
        "agent_radius": float(agent_radius),
        **seeds,
    }


def build_exit_path_state(
    exit_id: str,
    direct_steering_info: dict[str, dict[str, Any]],
    seed: int,
    spawn_key: SpawnKey,
    *,
    agent_radius: float,
    familiarity: Any = "full",
    entrance: str | list[str] | None = None,
    no_known_exit: str | None = None,
) -> dict[str, Any]:
    """Build DS state that steers an agent straight to the exit *exit_id*.

    The agent's origin is the exit itself, a stage graph node with no route
    onward, so the initial exit choice and the reroute pass find nothing to
    rank and the nearest-exit assignment of a distribution without a journey
    is kept (#434).
    """
    stage_configs: dict[str, dict[str, Any]] = {}
    for stage_key, info in direct_steering_info.items():
        stage_configs[stage_key] = {
            "polygon": info.get("polygon"),
            "stage_type": info.get("stage_type", "checkpoint"),
            "waiting_time": float(info.get("waiting_time", 0.0)),
            "waiting_time_distribution": info.get(
                "waiting_time_distribution", "constant"
            ),
            "waiting_time_std": float(info.get("waiting_time_std", 1.0)),
            "enable_throughput_throttling": bool(
                info.get("enable_throughput_throttling", False)
            ),
            "max_throughput": float(info.get("max_throughput", 1.0)),
            "speed_factor": _normalize_speed_factor(info.get("speed_factor", 1.0)),
        }
    target_rng = agent_rng(seed, spawn_key, PURPOSE_TARGET)
    target = _random_point_in_polygon(
        direct_steering_info[exit_id]["polygon"], target_rng
    )
    return {
        "mode": "path",
        "path_choices": {},
        "stage_configs": stage_configs,
        "current_origin": exit_id,
        "current_target_stage": exit_id,
        "target": target,
        "target_assigned": False,
        "state": "to_target",
        "wait_until": None,
        "step_index": 0,
        "agent_radius": float(agent_radius),
        **steering_seeds(seed, spawn_key),
        "familiarity": familiarity,
        "entrance": entrance,
        "no_known_exit": no_known_exit,
    }


def initialize_simulation_from_json(
    json_path: str,
    simulation: jps.Simulation,
    walkable_area: pedpy.WalkableArea,
    seed: int = 42,
    model_type: str = "CollisionFreeSpeedModel",
    global_parameters=None,
) -> tuple[dict[str, Any], list[tuple[float, float]], dict[int, float]]:
    """
    Initialize a JuPedSim simulation from a JSON configuration with fallback logic.
    """
    try:
        with open(json_path, "r") as f:
            data = json.load(f)
    except (json.JSONDecodeError, FileNotFoundError) as e:
        raise ValueError(f"Error loading JSON configuration: {e}")

    normalize_distribution_speed_aliases(data)

    # Only require exits - everything else can be fallback
    if "exits" not in data or not data["exits"]:
        raise ValueError("At least one exit is required in JSON configuration")

    # Without distributions, or without journeys and transitions, the
    # fallback set-up places the agents.
    needs_fallback = _uses_fallback(data)
    check_journey_transitions(data)

    if "checkpoints" not in data and "waiting_polygons" not in data:
        data["checkpoints"] = {}

    if "transitions" not in data:
        data["transitions"] = []

    if needs_fallback:
        result_data, positions, agent_radii, spawning_info = _initialize_with_fallback(
            simulation, data, walkable_area, seed, model_type, global_parameters
        )
        # Return empty spawning_info for fallback
        return result_data, positions, agent_radii, spawning_info
    else:
        # Use original logic for complete configurations
        result_data, positions, agent_radii, spawning_info = (
            _initialize_complete_config(
                simulation, data, walkable_area, seed, model_type, global_parameters
            )
        )
        return result_data, positions, agent_radii, spawning_info


def _initialize_complete_config(
    simulation: jps.Simulation,
    data: dict[str, Any],
    walkable_area: pedpy.WalkableArea,
    seed: int,
    model_type: str,
    global_parameters=None,
) -> tuple[dict[str, Any], list[tuple[float, float]], dict[int, float]]:
    """Original initialization logic for complete configurations"""
    stage_map, direct_steering_info = _add_stages(simulation, data)
    dist_geom, dist_params = _process_distributions(data, global_parameters)
    direct_steering_keys = set(direct_steering_info.keys())
    journey_data = _create_journeys(simulation, data, stage_map, direct_steering_keys)
    # Always present: an incapacitated agent is switched onto it (#145).
    global_ds_stage_id = simulation.add_direct_steering_stage()
    global_ds_journey = jps.JourneyDescription([global_ds_stage_id])
    global_ds_journey_id = simulation.add_journey(global_ds_journey)

    positions, agent_radii, spawning_info = _add_agents(
        simulation=simulation,
        data=data,
        stage_map=stage_map,
        dist_geom=dist_geom,
        dist_params=dist_params,
        journey_data=journey_data,
        walkable_area=walkable_area,
        seed=seed,
        model_type=model_type,
        global_parameters=global_parameters,
        direct_steering_info=direct_steering_info,
        global_ds_journey_id=global_ds_journey_id,
        global_ds_stage_id=global_ds_stage_id,
    )

    # Inject direct steering info into spawning_info
    spawning_info["direct_steering_info"] = direct_steering_info
    spawning_info["global_ds_journey_id"] = global_ds_journey_id
    spawning_info["global_ds_stage_id"] = global_ds_stage_id

    return (
        {
            "stage_map": stage_map,
            "journey_ids": journey_data["journey_ids"],
        },
        positions,
        agent_radii,
        spawning_info,
    )


def _initialize_with_fallback(
    simulation: jps.Simulation,
    data: dict[str, Any],
    walkable_area: pedpy.WalkableArea,
    seed: int,
    model_type: str,
    global_parameters=None,
) -> tuple[dict[str, Any], list[tuple[float, float]], dict[int, float], dict[str, Any]]:
    """Fallback initialization logic"""
    import numpy as np
    from shapely.geometry import Polygon

    # print("Data:", data)

    spawn_defaults = _deck_spawn_defaults(global_parameters)

    # Step 1: Add exits to simulation
    stage_map = {}
    exits = []
    exit_geometries = {}
    direct_steering_info = {}

    for exit_id, exit_data in data.get("exits", {}).items():
        if "coordinates" in exit_data:
            coords = exit_data["coordinates"]
            if isinstance(coords, list) and len(coords) >= 3:
                exit_polygon = Polygon(coords)
                exits.append(exit_polygon)

                enable_throttling = _normalize_bool(
                    exit_data.get("enable_throughput_throttling", False)
                )
                ds_stage = simulation.add_direct_steering_stage()
                stage_map[exit_id] = ds_stage
                exit_geometries[exit_id] = exit_polygon

                direct_steering_info[exit_id] = {
                    "polygon": exit_polygon,
                    "waiting_time": 0.0,
                    "waiting_time_distribution": "constant",
                    "waiting_time_std": 0.0,
                    "speed_factor": 1.0,
                    "ds_stage_id": ds_stage,
                    "enable_throughput_throttling": enable_throttling,
                    "max_throughput": float(exit_data.get("max_throughput", 0.0)),
                    "stage_type": "exit",
                    "capacity_agents_per_s": exit_data.get("capacity_agents_per_s"),
                    **_exit_schedule(exit_id, exit_data),
                    "signed": exit_data.get("sign") is not False,
                }

    if not exits:
        raise ValueError("No valid exits found in configuration")

    # Preserve checkpoint direct-steering metadata even in fallback mode so
    # runtime zone speed factors can still be applied without explicit journeys.
    checkpoint_data = data.get("checkpoints", {}) or data.get("waiting_polygons", {})
    for cp_id, cp_data in checkpoint_data.items():
        coordinates = cp_data.get("coordinates", [])
        if not coordinates:
            continue
        try:
            checkpoint_polygon = Polygon(coordinates)
        except (ValueError, TypeError) as exc:
            raise ValueError(
                f"checkpoints.{cp_id}: coordinates do not form a polygon: {exc}"
            ) from exc
        waiting_time, enable_throttling, speed_factor = _normalize_checkpoint_mode(
            cp_data.get("waiting_time", 0),
            cp_data.get("enable_throughput_throttling", False),
            cp_data.get("speed_factor", 1.0),
        )
        direct_steering_info[cp_id] = {
            "polygon": checkpoint_polygon,
            "waiting_time": waiting_time,
            "waiting_time_distribution": cp_data.get(
                "waiting_time_distribution", "constant"
            ),
            "waiting_time_std": cp_data.get("waiting_time_std", 1.0),
            "speed_factor": speed_factor,
            "enable_throughput_throttling": enable_throttling,
            "max_throughput": cp_data.get("max_throughput", 1.0),
            "stage_type": "checkpoint",
            "signed": cp_data.get("sign") is not False,
        }

    # Geometry-only speed zones are applied at runtime and are not journey stages.
    for zone_id, zone_data in data.get("zones", {}).items():
        coordinates = zone_data.get("coordinates", [])
        if not coordinates:
            continue
        try:
            zone_polygon = Polygon(coordinates)
        except (ValueError, TypeError) as exc:
            raise ValueError(
                f"zones.{zone_id}: coordinates do not form a polygon: {exc}"
            ) from exc
        direct_steering_info[zone_id] = {
            "polygon": zone_polygon,
            "waiting_time": 0.0,
            "waiting_time_distribution": "constant",
            "waiting_time_std": 0.0,
            "speed_factor": _normalize_speed_factor(zone_data.get("speed_factor", 1.0)),
            "enable_throughput_throttling": False,
            "max_throughput": 0.0,
            "stage_type": "zone",
        }

    # Step 2: Handle distributions (use walkable area if none provided)
    distributions, distribution_params, distribution_keys = _fallback_spawn_areas(
        data, walkable_area.polygon, spawn_defaults
    )
    if distribution_keys == [WALKABLE_AREA_KEY]:
        print("No valid distributions found; using walkable area as fallback")

    # Walking distances for the nearest-exit assignment (#610, D4).
    routing_engine = jps.RoutingEngine(walkable_area.polygon)

    # Step 3: Create a single global DS journey for all fallback agents
    global_ds_stage_id = simulation.add_direct_steering_stage()
    global_ds_journey = jps.JourneyDescription([global_ds_stage_id])
    global_ds_journey_id = simulation.add_journey(global_ds_journey)

    # Step 5: Handle flow spawning vs immediate spawning
    spawning_freqs_and_numbers = []
    starting_pos_per_source = []
    num_agents_per_source = []
    flow_distributions = []
    has_flow_spawning = False

    all_positions = []
    agent_radii = {}
    agent_counter = 0
    fallback_agent_wait_info = {}

    immediate_spawn_distributions = []

    np.random.seed(seed)

    # Separate flow spawning from immediate spawning
    for i, (dist_area, dist_params) in enumerate(
        zip(distributions, distribution_params)
    ):
        dist_key_str = distribution_keys[i]
        use_flow_spawning = dist_params.get("use_flow_spawning", False)
        dist_mode, requested_n_agents = _get_distribution_mode_and_count(dist_params)
        flow_schedule = _normalized_flow_schedule(dist_params)
        initial_n_agents = _initial_number(
            dist_params, flow_schedule, requested_n_agents
        )

        if (
            dist_mode == "by_number"
            and requested_n_agents <= 0
            and initial_n_agents <= 0
            and not flow_schedule
        ):
            continue

        clean_dist_area = _clip_spawn_area(dist_area, walkable_area.polygon)

        if clean_dist_area.is_empty:
            print(f"Warning: Distribution area {i} is outside walkable area")
            continue

        if flow_schedule:
            has_flow_spawning = True

            for schedule_entry in flow_schedule:
                max_radius = _get_max_agent_radius(dist_params)
                max_capacity = _estimate_max_capacity(clean_dist_area, max_radius)
                n_agents = schedule_entry["number"]
                flow_start_time, flow_end_time = _schedule_window(
                    schedule_entry, dist_key_str, simulation.delta_time()
                )
                flow_duration = flow_end_time - flow_start_time
                _check_flow_rate(dist_key_str, n_agents, flow_duration, max_capacity)

                flow_params = dict(dist_params)
                flow_params["number"] = n_agents
                flow_params["use_flow_spawning"] = True
                flow_params["flow_start_time"] = flow_start_time
                flow_params["flow_end_time"] = flow_end_time

                frequency = flow_duration / n_agents
                agents_per_spawn = 1

                spawning_freqs_and_numbers.append([frequency, agents_per_spawn])
                num_agents_per_source.append(n_agents)

                positions = jps.distribute_until_filled(
                    polygon=clean_dist_area,
                    distance_to_agents=2 * max_radius,
                    distance_to_polygon=max_radius,
                    seed=distribution_seed(seed, dist_key_str, PURPOSE_FLOW_POSITIONS),
                )
                shuffle_rng = random.Random(
                    distribution_seed(seed, dist_key_str, PURPOSE_FLOW_SHUFFLE)
                )
                shuffle_rng.shuffle(positions)
                starting_pos_per_source.append(positions)

                flow_distributions.append(
                    {
                        "dist_index": i,
                        "dist_key": dist_key_str,
                        "params": flow_params,
                        "start_time": flow_start_time,
                        "end_time": flow_end_time,
                        "area": clean_dist_area,
                    }
                )

            if initial_n_agents > 0:
                immediate_params = dict(dist_params)
                immediate_params["number"] = initial_n_agents
                immediate_params["use_flow_spawning"] = False
                immediate_spawn_distributions.append(
                    {
                        "area": clean_dist_area,
                        "params": immediate_params,
                        "index": i,
                        "dist_key": dist_key_str,
                    }
                )

            print(
                f"Flow spawning: {dist_key_str} - {sum(entry['number'] for entry in flow_schedule)} scheduled agents"
            )

        elif use_flow_spawning:
            has_flow_spawning = True

            max_radius = _get_max_agent_radius(dist_params)
            max_capacity = _estimate_max_capacity(clean_dist_area, max_radius)

            # Flow spawning: agents spawn over time so the full requested
            # count is valid even if it exceeds simultaneous capacity.
            if dist_mode == "by_number":
                n_agents = requested_n_agents
            else:  # by_percentage
                n_agents = _percentage_count(dist_params, clean_dist_area)

            if n_agents <= 0:
                print(f"Warning: No agents fit in distribution {i}")
                continue

            # Get flow parameters
            flow_start_time = max(0, dist_params.get("flow_start_time", 0))
            flow_end_time = max(
                flow_start_time + 0.1, dist_params.get("flow_end_time", 10)
            )
            flow_duration = flow_end_time - flow_start_time

            # Validate flow rate does not exceed area capacity
            _check_flow_rate(dist_key_str, n_agents, flow_duration, max_capacity)

            dist_params["number"] = n_agents

            # Calculate frequency (seconds between spawns)
            frequency = flow_duration / n_agents
            agents_per_spawn = 1  # spawn 1 agent at a time for smooth flow

            spawning_freqs_and_numbers.append([frequency, agents_per_spawn])
            num_agents_per_source.append(n_agents)

            positions = jps.distribute_until_filled(
                polygon=clean_dist_area,
                distance_to_agents=2 * max_radius,
                distance_to_polygon=max_radius,
                seed=distribution_seed(seed, dist_key_str, PURPOSE_POSITIONS),
            )
            shuffle_rng = random.Random(
                distribution_seed(seed, dist_key_str, PURPOSE_SHUFFLE)
            )
            shuffle_rng.shuffle(positions)
            starting_pos_per_source.append(positions)

            # Store flow distribution info
            flow_distributions.append(
                {
                    "dist_index": i,
                    "dist_key": dist_key_str,
                    "params": dist_params,
                    "start_time": flow_start_time,
                    "end_time": flow_end_time,
                    "area": clean_dist_area,
                }
            )

            print(
                f"Flow spawning: {dist_key_str} - {n_agents} agents over {flow_duration}s"
            )

        else:
            # Store for immediate spawning
            immediate_spawn_distributions.append(
                {
                    "area": clean_dist_area,
                    "params": dist_params,
                    "index": i,
                    "dist_key": dist_key_str,
                }
            )

    # Handle immediate spawning (with optional premovement)
    premovement_times = {}  # Dictionary mapping agent_id -> (premovement_time, position)
    has_premovement = False

    seeded_positions = _seed_shared_areas(immediate_spawn_distributions, seed)
    fill_placement: dict[str, dict[str, int]] = {}
    # Spawn key of every agent placed here, assigned as it is added so that
    # every per-agent draw can be seeded from it.
    spawn_keys: dict[int, SpawnKey] = {}
    origin_counts: dict[str, int] = {}
    agent_distributions: dict[int, str] = {}

    for spawn_data in immediate_spawn_distributions:
        try:
            positions = seeded_positions[spawn_data["index"]]
        except Exception as e:
            error_msg = (
                f"CRITICAL: Failed to place agents in distribution area {spawn_data['index']}. "
                f"Error: {e!s}. This usually means the spawn area is too small or crowded. "
                f"Consider: 1) Making the distribution area larger, 2) Reducing the number of agents, "
                f"3) Increasing distance between agents, or 4) Checking for obstacles in the area."
            )
            print(f"ERROR: {error_msg}")
            raise Exception(error_msg)

        _report_fill(
            fill_placement,
            spawn_data["dist_key"],
            spawn_data["params"],
            spawn_data["area"],
            len(positions),
        )

        # Check if this distribution uses premovement
        use_premovement = spawn_data["params"].get("use_premovement", False)

        # Generate premovement times if enabled
        agent_premovement_times = None
        if use_premovement:
            has_premovement = True
            dist_type = spawn_data["params"].get("premovement_distribution", "gamma")
            param_a = spawn_data["params"].get("premovement_param_a")
            param_b = spawn_data["params"].get("premovement_param_b")
            premovement_seed = spawn_data["params"].get("premovement_seed")

            # Use custom parameters if provided, otherwise use presets
            dist_params = _premovement_params(dist_type, param_a, param_b)

            # Use distribution-specific seed or global seed
            if premovement_seed is None:
                premovement_seed = distribution_seed(
                    seed, spawn_data["dist_key"], PURPOSE_PREMOVEMENT
                )

            distribution = create_premovement_distribution(
                dist_type, dist_params, premovement_seed
            )
            agent_premovement_times = _offset_times(
                distribution.sample(len(positions)),
                spawn_data["params"],
                spawn_data["dist_key"],
            )
        else:
            _premovement_offset_unused(spawn_data["params"], spawn_data["dist_key"])

        # Sample per-agent radius and v0
        rng = np.random.RandomState(
            distribution_seed(seed, spawn_data["dist_key"], PURPOSE_AGENT_VALUES)
        )
        sampled_radii, sampled_v0s = _sample_agent_values(
            spawn_data["params"], len(positions), rng
        )

        # Build stage configs for DS navigation (only needed if throttled exits exist)
        stage_configs = {}
        if direct_steering_info:
            for sk, info in direct_steering_info.items():
                stage_configs[sk] = {
                    "polygon": info.get("polygon"),
                    "stage_type": info.get("stage_type", "exit"),
                    "waiting_time": float(info.get("waiting_time", 0.0)),
                    "waiting_time_distribution": info.get(
                        "waiting_time_distribution", "constant"
                    ),
                    "waiting_time_std": float(info.get("waiting_time_std", 1.0)),
                    "enable_throughput_throttling": bool(
                        info.get("enable_throughput_throttling", False)
                    ),
                    "max_throughput": float(info.get("max_throughput", 1.0)),
                    "speed_factor": _normalize_speed_factor(
                        info.get("speed_factor", 1.0)
                    ),
                }

        # The spawn area's own node in the stage graph, keyed as it is in the
        # scenario JSON. The no-distributions fallback synthesises the key
        # "__walkable_area__", which the graph has no node for, so it is
        # rejected here and the old exit-as-origin behaviour is kept on that
        # branch rather than handing routing a source it cannot resolve.
        spawn_key = spawn_data.get("dist_key")
        if spawn_key not in (data.get("distributions") or {}):
            spawn_key = None

        # Add agents with nearest exit assignment — all on global DS journey
        for idx, pos in enumerate(positions):
            nearest_exit_id = _find_nearest_exit(
                pos,
                exit_geometries=exit_geometries,
                routing_engine=routing_engine,
                walkable=walkable_area.polygon,
            )
            spawn_origin = spawn_key or nearest_exit_id

            agent_radius = float(sampled_radii[idx])
            agent_v0 = float(sampled_v0s[idx])

            # Modify agent parameters based on premovement
            agent_params_dict = {
                "radius": agent_radius,
                "v0": 0.0 if use_premovement else agent_v0,
            }

            agent_params = create_agent_parameters(
                model_type=model_type,
                position=pos,
                params=agent_params_dict,
                global_params=global_parameters,
                journey_id=global_ds_journey_id,
                stage_id=global_ds_stage_id,
            )

            try:
                agent_id = simulation.add_agent(agent_params)
            except RuntimeError as error:
                raise _insertion_error(spawn_data["dist_key"], error) from error
            key = assign_spawn_key(spawn_keys, origin_counts, agent_id, INITIAL_ORIGIN)
            agent_distributions[agent_id] = spawn_data["dist_key"]
            all_positions.append(pos)
            agent_radii[agent_id] = agent_radius

            # Build DS wait info for ALL agents to navigate to nearest exit
            target_rng = agent_rng(seed, key, PURPOSE_TARGET)
            exit_polygon = direct_steering_info[nearest_exit_id]["polygon"]
            target = _random_point_in_polygon(exit_polygon, target_rng)
            fallback_agent_wait_info[agent_id] = {
                "mode": "path",
                "path_choices": {},
                "stage_configs": stage_configs,
                # Where the agent is coming *from*, which is its spawn area --
                # not the exit it is heading for. Routing ranks every exit
                # reachable from this node, so naming the target exit here
                # collapses the ranking to that one exit at zero cost and the
                # cognitive map is never consulted. The flow-spawning branch in
                # scenario.py has always used the spawn key; this one did not.
                "current_origin": spawn_origin,
                "current_target_stage": nearest_exit_id,
                "target": target,
                "target_assigned": False,
                "state": "to_target",
                "wait_until": None,
                "step_index": 0,
                "agent_radius": agent_radius,
                **steering_seeds(seed, key),
                # Carried so the reroute pass can seed a cognitive map from
                # them; without these every agent is treated as fully familiar
                # and sign legibility can never bind.
                "familiarity": spawn_data["params"].get("familiarity", "full"),
                "entrance": spawn_data["params"].get("entrance"),
                "no_known_exit": spawn_data["params"].get("no_known_exit"),
            }

            # Store premovement time and desired speed for this agent
            if use_premovement and agent_premovement_times is not None:
                premovement_times[agent_id] = {
                    "premovement_time": float(agent_premovement_times[idx]),
                    "position": pos,
                    "desired_speed": agent_v0,
                    "activated": False,
                    "distribution": spawn_data["dist_key"],
                }

            agent_counter += 1

    # Prepare spawning info for flow spawning and premovement
    agent_counter_per_source = [0] * len(flow_distributions)

    spawning_info = {
        "has_flow_spawning": has_flow_spawning,
        "spawning_freqs_and_numbers": spawning_freqs_and_numbers,
        "starting_pos_per_source": starting_pos_per_source,
        "num_agents_per_source": num_agents_per_source,
        "agent_counter_per_source": agent_counter_per_source,
        "flow_distributions": flow_distributions,
        "model_type": model_type,
        "global_parameters": global_parameters,
        "stage_map": stage_map,
        "exit_geometries": exit_geometries,
        "exits": exits,
        "has_premovement": has_premovement,
        "fill_placement": fill_placement,
        "premovement_times": premovement_times,
        "agent_wait_info": fallback_agent_wait_info,
        "spawn_keys": spawn_keys,
        "origin_counts": origin_counts,
        "agent_distributions": agent_distributions,
        "direct_steering_info": direct_steering_info,
        "global_ds_journey_id": global_ds_journey_id,
        "global_ds_stage_id": global_ds_stage_id,
    }

    return (
        {
            "stage_map": stage_map,
            "journey_ids": {},
        },
        all_positions,
        agent_radii,
        spawning_info,
    )


def _exit_aim(exit_geom, walkable) -> tuple[float, float]:
    """A point of the exit inside the walkable area, to measure a walk to.

    An exit polygon can reach past the walkable boundary, and a routing
    query to a point outside it falls back to a straight line.
    """
    inside = exit_geom.intersection(walkable) if walkable is not None else exit_geom
    if inside.is_empty:
        inside = exit_geom
    point = inside.representative_point()
    return (point.x, point.y)


def _exit_distance(position: tuple, exit_geom, routing_engine, walkable) -> float:
    """Walking distance from *position* to the exit, or straight-line without
    a routing engine."""
    if routing_engine is None:
        return float(Point(position).distance(exit_geom))
    from .route_graph import _walkable_distance

    return _walkable_distance(
        routing_engine, tuple(position), _exit_aim(exit_geom, walkable)
    )


def _find_nearest_exit(
    position: tuple,
    stage_map: dict | None = None,
    exits: list | None = None,
    exit_geometries: dict | None = None,
    *,
    routing_engine=None,
    walkable=None,
):
    """Find the key of the nearest exit to the given position.

    With *routing_engine* (a ``jupedsim.RoutingEngine`` over *walkable*)
    exits in *exit_geometries* are compared by walking distance, so a wall
    between an agent and an exit counts (#610, D4). This is the default
    route of an agent of a distribution without a journey that knows no
    exit.
    """

    point = Point(position)
    min_distance = float("inf")
    nearest_stage_id = None

    if exit_geometries:
        for stage_id, exit_geom in exit_geometries.items():
            distance = _exit_distance(position, exit_geom, routing_engine, walkable)
            if distance < min_distance:
                min_distance = distance
                nearest_stage_id = stage_id
        if nearest_stage_id is not None:
            return nearest_stage_id

    if stage_map and exits:
        preferred_stage_ids = [
            stage_id
            for stage_key, stage_id in stage_map.items()
            if isinstance(stage_key, str) and stage_key.startswith("jps-exits_")
        ]
        if not preferred_stage_ids:
            preferred_stage_ids = [
                stage_id
                for stage_key, stage_id in stage_map.items()
                if isinstance(stage_key, str) and "exit" in stage_key.lower()
            ]
        if not preferred_stage_ids and len(stage_map) == len(exits):
            preferred_stage_ids = list(stage_map.values())
        if not preferred_stage_ids:
            preferred_stage_ids = list(stage_map.values())[: len(exits)]

        for stage_id, exit_geom in zip(preferred_stage_ids, exits):
            if stage_id == -1:
                continue
            distance = point.distance(exit_geom)

            if distance < min_distance:
                min_distance = distance
                nearest_stage_id = stage_id
        if nearest_stage_id is not None:
            return nearest_stage_id

    raise ValueError("No exits available for nearest-exit assignment")


_BUFFER_WARNED: set[bytes] = set()


def _warn_buffer_failed(polygon, exc: Exception) -> None:
    """Warn once per polygon that its inner buffer failed (spawns use the polygon)."""
    key = polygon.wkb
    if key in _BUFFER_WARNED:
        return
    _BUFFER_WARNED.add(key)
    _logger.warning(
        "Inner buffer of a spawn polygon failed (%s); placing agents in the "
        "polygon itself, without clearance from its border.",
        exc,
    )


def _random_point_in_polygon(polygon, rng, min_clearance: float = 0.2):
    """Generate a random point inside a polygon, preferring interior clearance."""

    candidate_polygon = polygon
    if min_clearance > 0:
        try:
            inner_polygon = polygon.buffer(-float(min_clearance))
            if not inner_polygon.is_empty:
                if hasattr(inner_polygon, "geoms"):
                    candidate_polygon = max(
                        inner_polygon.geoms, key=lambda geom: geom.area
                    )
                else:
                    candidate_polygon = inner_polygon
        except shapely.errors.GEOSException as exc:
            _warn_buffer_failed(polygon, exc)
            candidate_polygon = polygon

    minx, miny, maxx, maxy = candidate_polygon.bounds
    for _ in range(1000):
        x = rng.uniform(minx, maxx)
        y = rng.uniform(miny, maxy)
        if candidate_polygon.contains(Point(x, y)):
            return (x, y)

    # Fallback to the original polygon when inner buffering was too restrictive.
    if candidate_polygon is not polygon:
        minx, miny, maxx, maxy = polygon.bounds
        for _ in range(1000):
            x = rng.uniform(minx, maxx)
            y = rng.uniform(miny, maxy)
            if polygon.contains(Point(x, y)):
                return (x, y)

    c = candidate_polygon.representative_point()
    return (c.x, c.y)


def _add_stages(
    simulation: jps.Simulation, data: dict[str, Any]
) -> tuple[dict[str, int], dict[str, dict]]:
    """Add checkpoints and exits. Returns (stage_map, direct_steering_info)."""
    stage_map = {}
    direct_steering_info = {}

    # Parse checkpoints (with backward compat for waiting_polygons key)
    checkpoint_data = data.get("checkpoints", {}) or data.get("waiting_polygons", {})
    for cp_id, cp_data in checkpoint_data.items():
        coordinates = cp_data.get("coordinates", [])
        if not coordinates:
            continue
        waiting_time, enable_throttling, speed_factor = _normalize_checkpoint_mode(
            cp_data.get("waiting_time", 0),
            cp_data.get("enable_throughput_throttling", False),
            cp_data.get("speed_factor", 1.0),
        )
        from shapely.geometry import Polygon as ShapelyPolygon

        polygon = ShapelyPolygon(coordinates)
        ds_stage = simulation.add_direct_steering_stage()
        direct_steering_info[cp_id] = {
            "polygon": polygon,
            "waiting_time": waiting_time,
            "waiting_time_distribution": cp_data.get(
                "waiting_time_distribution", "constant"
            ),
            "waiting_time_std": cp_data.get("waiting_time_std", 1.0),
            "speed_factor": speed_factor,
            "ds_stage_id": ds_stage,
            "enable_throughput_throttling": enable_throttling,
            "max_throughput": cp_data.get("max_throughput", 1.0),
            "signed": cp_data.get("sign") is not False,
        }
        stage_map[cp_id] = ds_stage
        print(
            f"Added DirectSteeringStage for checkpoint {cp_id}: time={cp_data.get('waiting_time', 0)}s"
        )

    # Zones are geometry modifiers and intentionally omitted from stage_map.
    for zone_id, zone_data in data.get("zones", {}).items():
        coordinates = zone_data.get("coordinates", [])
        if not coordinates:
            continue
        from shapely.geometry import Polygon as ShapelyPolygon

        polygon = ShapelyPolygon(coordinates)
        direct_steering_info[zone_id] = {
            "polygon": polygon,
            "waiting_time": 0.0,
            "waiting_time_distribution": "constant",
            "waiting_time_std": 0.0,
            "speed_factor": _normalize_speed_factor(zone_data.get("speed_factor", 1.0)),
            "enable_throughput_throttling": False,
            "max_throughput": 0.0,
            "stage_type": "zone",
        }

    for exit_id, exit_data in data.get("exits", {}).items():
        coordinates = exit_data.get("coordinates", [])
        if not coordinates:
            continue
        from shapely.geometry import Polygon as ShapelyPolygon

        exit_polygon = ShapelyPolygon(coordinates)
        enable_throttling = _normalize_bool(
            exit_data.get("enable_throughput_throttling", False)
        )

        if enable_throttling:
            ds_stage = simulation.add_direct_steering_stage()
            stage_map[exit_id] = ds_stage
        else:
            ds_stage = simulation.add_direct_steering_stage()
            stage_map[exit_id] = simulation.add_exit_stage(exit_polygon)

        # Always include exits in direct_steering_info so DS-routed agents
        # (e.g. coming from a checkpoint) can navigate to and be removed at exits.
        direct_steering_info[exit_id] = {
            "polygon": exit_polygon,
            "waiting_time": 0.0,
            "waiting_time_distribution": "constant",
            "waiting_time_std": 0.0,
            "speed_factor": 1.0,
            "ds_stage_id": ds_stage,
            "enable_throughput_throttling": enable_throttling,
            "max_throughput": float(exit_data.get("max_throughput", 0.0)),
            "stage_type": "exit",
            "capacity_agents_per_s": exit_data.get("capacity_agents_per_s"),
            **_exit_schedule(exit_id, exit_data),
            "signed": exit_data.get("sign") is not False,
        }

    for dist_id, dist_data in data.get("distributions", {}).items():
        # Distributions don't need to be added as stages in JuPedSim,
        # but we need them in stage_map for journey creation
        stage_map[dist_id] = -1

    return stage_map, direct_steering_info


def _process_distributions(
    data: dict[str, Any],
    global_parameters=None,
    *,
    premovement_default: bool = True,
) -> tuple[dict[str, list[list[float]]], dict[str, dict[str, Any]]]:
    """Process distribution geometries from JSON.

    ``premovement_default=False`` leaves out the FDS+Evac pre-movement
    default and its warning, for a check that reads counts and radii only.
    """
    dist_geom = {}
    dist_params = {}
    spawn_defaults = _deck_spawn_defaults(global_parameters)

    for dist_id, dist_data in data.get("distributions", {}).items():
        dist_geom[dist_id] = dist_data["coordinates"]
        dist_params[dist_id] = _distribution_params(
            dist_id, dist_data, spawn_defaults, premovement_default
        )

    return dist_geom, dist_params


def _distribution_params(dist_id, dist_data, spawn_defaults, premovement_default):
    """The spawn parameters of one distribution, as both set-up paths read them."""
    params = parameters_as_dict(dist_data.get("parameters")) or {}
    _convert_distribution_spawn_values(params, dist_id)
    _convert_flow_schedule(params, dist_id)
    params = _apply_premovement_preset(params, dist_id)
    if premovement_default:
        params = _apply_default_premovement(params, dist_id)
    spawn_params = _spawn_params(params, spawn_defaults)
    _copy_premovement_offset(params, spawn_params, dist_id)
    return spawn_params


def _spawn_params(params: dict[str, Any], spawn_defaults) -> dict[str, Any]:
    """*params* on the fixed key list of the set-up, deck defaults filled in."""
    return {
        "number": params.get("number", spawn_defaults["number"]),
        "radius": params.get("radius", spawn_defaults["radius"]),
        "v0": params.get("v0", spawn_defaults["v0"]),
        "use_flow_spawning": params.get("use_flow_spawning", False),
        "flow_start_time": params.get("flow_start_time", 0),
        "flow_end_time": params.get("flow_end_time", 10),
        # Scheduled windows replace the single flow window; initial_number is
        # the count placed at the start beside them, unused without them.
        "flow_schedule": params.get("flow_schedule", []),
        "initial_number": params.get("initial_number", 0),
        "use_premovement": params.get("use_premovement", False),
        "premovement_distribution": params.get("premovement_distribution", "gamma"),
        "premovement_param_a": params.get("premovement_param_a", None),
        "premovement_param_b": params.get("premovement_param_b", None),
        "premovement_seed": params.get("premovement_seed", None),
        "radius_distribution": params.get("radius_distribution", "constant"),
        "radius_std": params.get("radius_std", None),
        "v0_distribution": params.get("v0_distribution", "constant"),
        "v0_std": params.get("v0_std", None),
        "distribution_mode": params.get("distribution_mode", "by_number"),
        "percentage": params.get("percentage", None),
        # Knowledge, not kinematics, but it travels with the spawn area: the
        # reroute pass seeds each agent's cognitive map from these two.
        "familiarity": params.get("familiarity", "full"),
        "entrance": params.get("entrance"),
        "no_known_exit": params.get("no_known_exit"),
    }


WALKABLE_AREA_KEY = "__walkable_area__"
"""Key of the spawn area the set-up without journeys uses when a deck has none."""


def _fallback_spawn_areas(
    data, walkable_polygon, spawn_defaults, *, premovement_default=True
):
    """Polygons, parameters and keys of the set-up without journeys.

    Distributions with fewer than three corners are left out; with none
    left, the whole walkable area spawns the deck's default count.
    """
    distributions = []
    distribution_params = []
    distribution_keys = []
    for dist_id, dist_data in (data.get("distributions") or {}).items():
        coords = dist_data.get("coordinates")
        if not isinstance(coords, list) or len(coords) < 3:
            continue
        distributions.append(Polygon(coords))
        distribution_keys.append(dist_id)
        distribution_params.append(
            _distribution_params(
                dist_id, dist_data, spawn_defaults, premovement_default
            )
        )
    if distributions:
        return distributions, distribution_params, distribution_keys
    params = (
        _apply_default_premovement({}, WALKABLE_AREA_KEY) if premovement_default else {}
    )
    return (
        [walkable_polygon],
        [_spawn_params(params, spawn_defaults)],
        [WALKABLE_AREA_KEY],
    )


def _journey_spawn_area(coords, walkable_polygon):
    """The spawn area of the set-up with journeys: *coords* within the walkable area.

    Raises for coordinates that make no valid polygon; that set-up warns and
    skips the distribution.
    """
    return shapely.intersection(Polygon(coords), walkable_polygon)


_INVALID_SPAWN_POLYGON = (shapely.errors.GEOSException, ValueError, TypeError)
"""What ``_journey_spawn_area`` raises for coordinates that make no valid polygon."""


def _clip_spawn_area(dist_area, walkable_polygon):
    """*dist_area* without the obstacles, within the walkable area."""
    holes = [Polygon(interior) for interior in walkable_polygon.interiors]
    obstacles_union = unary_union(holes) if holes else None
    if obstacles_union and not obstacles_union.is_empty:
        dist_area = dist_area.difference(obstacles_union)
    return shapely.intersection(dist_area, walkable_polygon)


def _is_routing_split_node(stage_key: Any) -> bool:
    """Routing split nodes are checkpoints (with backward compat for waypoints/waiting_polygons)."""
    return isinstance(stage_key, str) and (
        stage_key.startswith("jps-checkpoints_")
        or stage_key.startswith("jps-waypoints_")
        or stage_key.startswith("jps-waiting_polygons_")
    )


def _distribution_stage_keys(stages: list[Any], distributions) -> list[str]:
    """The spawn areas among *stages*, first-seen order, each once.

    A stage is a spawn area when it is a key of *distributions*, whatever
    its name (#409).
    """
    keys = [
        stage for stage in stages if isinstance(stage, str) and stage in distributions
    ]
    return list(dict.fromkeys(keys))


def _create_journeys_with_percentages(
    simulation: jps.Simulation,
    data: dict[str, Any],
    stage_map: dict[str, int],
    direct_steering_keys: set | None = None,
) -> dict[str, Any]:
    """Enhanced journey creation with percentage-based routing"""

    journey_ids = {}
    journey_variants = {}
    waypoint_routing = data.get("waypoint_routing", {})
    journey_endpoints = {}

    direct_steering_keys = direct_steering_keys or set()
    distributions = data.get("distributions") or {}

    # Index transitions by journey id for robust stage ordering decisions.
    transitions_by_journey = defaultdict(list)
    for tr in data.get("transitions", []):
        jid = tr.get("journey_id")
        if jid:
            transitions_by_journey[jid].append(tr)

    # Enforce explicit branching: a routing split node with multiple outgoing edges in one
    # journey must have explicit waypoint_routing for that node/journey.
    for jid, transitions in transitions_by_journey.items():
        outgoing = defaultdict(set)
        for tr in transitions:
            from_key = tr.get("from")
            to_key = tr.get("to")
            if from_key and to_key:
                outgoing[from_key].add(to_key)

        for from_key, targets in outgoing.items():
            if not _is_routing_split_node(from_key):
                continue
            if len(targets) <= 1:
                continue

            routing_cfg = waypoint_routing.get(from_key, {}).get(jid)
            if not routing_cfg or not routing_cfg.get("destinations"):
                raise ValueError(
                    f"Explicit routing required for {from_key} in {jid}: "
                    f"{len(targets)} outgoing connections found."
                )

            destinations = routing_cfg.get("destinations", [])
            configured_targets = {
                d.get("target") for d in destinations if d.get("target")
            }
            missing_targets = [t for t in targets if t not in configured_targets]
            if missing_targets:
                raise ValueError(
                    f"Explicit routing for {from_key} in {jid} is incomplete. "
                    f"Missing targets: {missing_targets}"
                )

            total_percentage = sum(float(d.get("percentage", 0)) for d in destinations)
            if total_percentage <= 0:
                raise ValueError(
                    f"Explicit routing for {from_key} in {jid} has invalid percentages "
                    f"(sum must be > 0)."
                )

    # First, create journey variants based on percentage routing
    for journey in data.get("journeys", []):
        jid = journey["id"]
        base_stages = journey["stages"]

        # Generate all possible journey variants for this journey
        variants = _generate_journey_variants(
            jid, base_stages, waypoint_routing, stage_map, distributions
        )
        if "spawn_weight" in journey:
            # A journey from journeys_v2 carries its share of the start area; its
            # waypoint_routing shares split that weight among the variants.
            variants = [
                (stages, journey["spawn_weight"] * pct / 100.0)
                for stages, pct in variants
            ]
        journey_variants[jid] = []

        for variant_idx, (variant_stages, percentage) in enumerate(variants):
            variant_id = f"{jid}_variant_{variant_idx}"

            # Filter out distributions first.
            actual_stages = [
                stage for stage in variant_stages if stage not in distributions
            ]

            # JuPedSim DirectSteeringStage may not be mixed with other stages.
            # Keep the initial regular segment; if the journey starts with direct steering,
            # keep only that direct steering stage.
            entry_stages = None

            # Prefer explicit transition topology: if a waiting stage is directly after a
            # distribution, start in that direct-steering stage.
            dist_to_ds = None
            journey_transitions = transitions_by_journey.get(jid, [])
            dist_keys = _distribution_stage_keys(variant_stages, distributions)
            for tr in journey_transitions:
                from_key = tr.get("from")
                to_key = tr.get("to")
                if from_key in dist_keys and to_key in direct_steering_keys:
                    dist_to_ds = to_key
                    break

            if dist_to_ds:
                entry_stages = [dist_to_ds]
            else:
                first_ds_idx = next(
                    (
                        idx
                        for idx, key in enumerate(actual_stages)
                        if key in direct_steering_keys
                    ),
                    None,
                )
                if first_ds_idx is None:
                    entry_stages = actual_stages
                elif first_ds_idx == 0:
                    entry_stages = [actual_stages[0]]
                else:
                    entry_stages = [
                        k
                        for k in actual_stages[:first_ds_idx]
                        if k not in direct_steering_keys
                    ]

            stage_ids = [stage_map[k] for k in entry_stages if k in stage_map]

            if len(stage_ids) >= 1:  # Need at least one actual stage (exit)
                jd = jps.JourneyDescription(stage_ids)

                # Set linear transitions for this variant (only between actual stages)
                for i in range(len(stage_ids) - 1):
                    jd.set_transition_for_stage(
                        stage_ids[i],
                        jps.Transition.create_fixed_transition(stage_ids[i + 1]),
                    )

                variant_journey_id = simulation.add_journey(jd)
                journey_variants[jid].append(
                    {
                        "id": variant_journey_id,
                        "stages": variant_stages,  # Keep original stages for reference
                        "actual_stages": actual_stages,  # Add filtered stages
                        "entry_stages": entry_stages,  # Initial stage segment used for the spawned journey
                        "distribution_stages": dist_keys,
                        "percentage": percentage,
                        "variant_name": variant_id,
                    }
                )

                # Store journey endpoints for compatibility
                dist_key = variant_stages[0] if variant_stages else None
                exit_key = variant_stages[-1] if variant_stages else None
                if dist_key and exit_key:
                    journey_endpoints[variant_id] = (dist_key, exit_key)

    # Create journeys_per_distribution for compatibility.
    journeys_per_distribution = defaultdict(list)
    for jid, variants in journey_variants.items():
        journey_def = next(
            (j for j in data.get("journeys", []) if j["id"] == jid), None
        )
        journey_distributions = (
            _distribution_stage_keys(journey_def.get("stages", []), distributions)
            if journey_def
            else []
        )

        for variant in variants:
            variant_distributions = _distribution_stage_keys(
                variant.get("stages", []), distributions
            )
            target_distributions = variant_distributions or journey_distributions

            for dist_key in target_distributions:
                journeys_per_distribution[dist_key].append(
                    {"original_journey_id": jid, "variant_data": variant}
                )
    return {
        "journey_ids": journey_ids,  # Keep for compatibility
        "journey_variants": journey_variants,
        "journey_endpoints": journey_endpoints,
        "journeys_per_distribution": journeys_per_distribution,
        "waypoint_routing": waypoint_routing,
    }


def _generate_journey_variants(
    journey_id: str,
    base_stages: list[str],
    waypoint_routing: dict,
    stage_map: dict[str, int],
    distributions=(),
) -> list[tuple[list[str], float]]:
    """Generate all possible journey variants with their percentages.

    *distributions* are the deck's spawn-area keys (#409).
    """
    _ = stage_map  # kept for compatibility with existing call sites

    if not waypoint_routing:
        return [(base_stages, 100.0)]

    variants = []

    # Find ALL distributions for this journey (not just the first one)
    sources = [stage for stage in base_stages if stage in distributions]
    if not sources:
        return [(base_stages, 100.0)]

    # Routing split nodes may be waypoints or waiting polygons.
    all_routing_nodes = [
        stage for stage in base_stages if _is_routing_split_node(stage)
    ]

    # Find split nodes that are targets of routing (not initial split nodes).
    target_routing_nodes = set()
    for node, journeys in waypoint_routing.items():
        if not _is_routing_split_node(node):
            continue
        if journey_id in journeys:
            for dest in journeys[journey_id].get("destinations", []):
                target = dest.get("target")
                if _is_routing_split_node(target):
                    target_routing_nodes.add(target)

    # Initial split nodes are those with routing rules but not targets of others.
    initial_routing_nodes = []
    for node in all_routing_nodes:
        if (
            node in waypoint_routing
            and journey_id in waypoint_routing[node]
            and node not in target_routing_nodes
        ):
            initial_routing_nodes.append(node)

    if not initial_routing_nodes:
        # Cyclic routing graphs can make every routing node a target. In that case,
        # start from the first routing node in journey order instead of discarding routing.
        if all_routing_nodes:
            initial_routing_nodes = [all_routing_nodes[0]]
        else:
            return [(base_stages, 100.0)]

    # Generate variants per source distribution so each source can be mapped independently.
    for reference_distribution in sources:
        for initial_node in initial_routing_nodes:
            paths = _explore_all_paths_from_waypoint(
                initial_node,
                journey_id,
                waypoint_routing,
                [reference_distribution],
                base_stages,
                visited=set(),
            )
            variants.extend(paths)

    return variants if variants else [(base_stages, 100.0)]


def _explore_all_paths_from_waypoint(
    waypoint: str,
    journey_id: str,
    waypoint_routing: dict,
    path_so_far: list[str],
    base_stages: list[str],
    visited: set | None = None,
) -> list[tuple[list[str], float]]:
    """Explore all paths from a given routing split node."""
    current_path = path_so_far + [waypoint]

    seen = set(visited or set())
    if waypoint in seen:
        routing_cfg = waypoint_routing.get(waypoint, {}).get(journey_id, {})
        terminal_destinations = [
            dest
            for dest in routing_cfg.get("destinations", [])
            if dest.get("target") and not _is_routing_split_node(dest.get("target"))
        ]
        if terminal_destinations:
            return [
                (current_path + [dest["target"]], float(dest.get("percentage", 0)))
                for dest in terminal_destinations
            ]
        return [(current_path, 100.0)]
    seen.add(waypoint)

    # Check if this split node has routing for this journey.
    if waypoint in waypoint_routing and journey_id in waypoint_routing[waypoint]:
        routing_config = waypoint_routing[waypoint][journey_id]
        destinations = routing_config.get("destinations", [])

        if destinations:
            # Split into multiple paths based on percentages
            paths = []
            for dest_config in destinations:
                target = dest_config.get("target")
                percentage = float(dest_config.get("percentage", 0))
                if not target:
                    continue

                if _is_routing_split_node(target):
                    # Continue exploring from this split node.
                    sub_paths = _explore_all_paths_from_waypoint(
                        target,
                        journey_id,
                        waypoint_routing,
                        current_path,
                        base_stages,
                        visited=seen,
                    )
                    # Scale percentages
                    for sub_path, sub_percentage in sub_paths:
                        paths.append((sub_path, percentage * sub_percentage / 100.0))
                else:
                    # Non-split targets can still have a fixed tail in base journey.
                    final_path = current_path + [target]
                    try:
                        target_idx = base_stages.index(target)
                    except ValueError:
                        target_idx = -1

                    if target_idx >= 0:
                        tail = base_stages[target_idx + 1 :]
                        terminal_paths = [(final_path, percentage)]
                        for tail_stage in tail:
                            if (
                                _is_routing_split_node(tail_stage)
                                and tail_stage in waypoint_routing
                                and journey_id in waypoint_routing[tail_stage]
                            ):
                                expanded_paths = []
                                for pth, pct in terminal_paths:
                                    sub_paths = _explore_all_paths_from_waypoint(
                                        tail_stage,
                                        journey_id,
                                        waypoint_routing,
                                        pth,
                                        base_stages,
                                        visited=seen,
                                    )
                                    for sub_path, sub_pct in sub_paths:
                                        expanded_paths.append(
                                            (sub_path, pct * sub_pct / 100.0)
                                        )
                                terminal_paths = expanded_paths
                                break

                            terminal_paths = [
                                (pth + [tail_stage], pct) for pth, pct in terminal_paths
                            ]

                        paths.extend(terminal_paths)
                    else:
                        paths.append((final_path, percentage))

            return paths if paths else [(current_path, 100.0)]

    # No routing or no destinations - handle gracefully.
    return [(current_path, 100.0)]


# Update the main function name call
def _create_journeys(
    simulation: jps.Simulation,
    data: dict[str, Any],
    stage_map: dict[str, int],
    direct_steering_keys: set | None = None,
) -> dict[str, Any]:
    """Wrapper to maintain compatibility"""
    return _create_journeys_with_percentages(
        simulation, data, stage_map, direct_steering_keys
    )


def _add_agents(
    simulation: jps.Simulation,
    data: dict[str, Any],
    stage_map: dict[str, int],
    dist_geom: dict[str, list[list[float]]],
    dist_params: dict[str, dict[str, Any]],
    journey_data: dict[str, Any],
    walkable_area: pedpy.WalkableArea,
    seed: int,
    model_type: str = "CollisionFreeSpeedModel",
    global_parameters=None,
    direct_steering_info=None,
    global_ds_journey_id=None,
    global_ds_stage_id=None,
) -> tuple[list[tuple[float, float]], dict[int, float], dict[str, Any]]:
    """Add agents to the simulation based on distributions and journeys."""
    journey_ids = journey_data["journey_ids"]
    journeys_per_distribution = journey_data["journeys_per_distribution"]

    np.random.seed(seed)
    all_positions = []
    agent_radii = {}
    current_agent_id = 0
    agent_wait_info = {}
    # Spawn key of every agent placed here, assigned as it is added so that
    # every per-agent draw can be seeded from it.
    spawn_keys: dict[int, SpawnKey] = {}
    origin_counts: dict[str, int] = {}

    # Create individual journeys for each exit for agents without explicit journeys.
    exit_to_journey = {}
    exit_geometries = {}
    for exit_id, exit_data in data.get("exits", {}).items():
        if exit_id in stage_map:
            stage_id = stage_map[exit_id]

            if "coordinates" in exit_data:
                exit_geometries[stage_id] = Polygon(exit_data["coordinates"])

            exit_has_journey = False
            for journey_def in data.get("journeys", []):
                if journey_def["id"] in journey_ids:
                    if exit_id in journey_def.get("stages", []):
                        exit_has_journey = True
                        exit_to_journey[stage_id] = journey_ids[journey_def["id"]]
                        break

            if not exit_has_journey:
                journey_desc = jps.JourneyDescription([stage_id])
                new_journey_id = simulation.add_journey(journey_desc)
                exit_to_journey[stage_id] = new_journey_id

    # Stage id of each throttled exit, which only the runtime can steer to.
    # A scheduled one is left out: an agent held to it could not leave once
    # it closes, so such a deck is still refused by the schedule check.
    throttled_exit_by_stage = {
        stage_map[exit_id]: exit_id
        for exit_id, info in (direct_steering_info or {}).items()
        if info.get("stage_type") == "exit"
        and info.get("enable_throughput_throttling")
        and info.get("open_from_s") is None
        and info.get("closed_after_s") is None
        and exit_id in stage_map
        and global_ds_journey_id is not None
    }

    def find_nearest_exit_journey(agent_position):
        """Find the nearest exit and return its journey_id and stage_id."""
        if not exit_geometries:
            if exit_to_journey:
                stage_id = list(exit_to_journey.keys())[0]
                return exit_to_journey[stage_id], stage_id
            raise ValueError("No exits available for agent assignment")

        from shapely.geometry import Point

        agent_point = Point(agent_position)
        min_distance = float("inf")
        nearest_stage_id = None

        for stage_id, exit_geometry in exit_geometries.items():
            distance = agent_point.distance(exit_geometry)
            if distance < min_distance:
                min_distance = distance
                nearest_stage_id = stage_id

        if nearest_stage_id is not None and nearest_stage_id in exit_to_journey:
            return exit_to_journey[nearest_stage_id], nearest_stage_id

        stage_id = list(exit_to_journey.keys())[0]
        return exit_to_journey[stage_id], stage_id

    spawning_freqs_and_numbers = []
    starting_pos_per_source = []
    num_agents_per_source = []
    flow_distributions = []
    has_flow_spawning = False

    # Process distributions to separate flow vs immediate spawning
    immediate_spawn_distributions = {}
    journeys_per_distribution = journey_data["journeys_per_distribution"]

    # dist_index is the distribution's position in the scenario, which is how
    # scenario.py looks up its familiarity and entrance.
    for dist_index, (dist_key, polygon) in enumerate(dist_geom.items()):
        params = dist_params[dist_key]
        dist_mode, requested_n_agents = _get_distribution_mode_and_count(params)
        use_flow_spawning = params.get("use_flow_spawning", False)
        flow_schedule = _normalized_flow_schedule(params)
        initial_n_agents = _initial_number(params, flow_schedule, requested_n_agents)

        if (
            dist_mode == "by_number"
            and requested_n_agents <= 0
            and initial_n_agents <= 0
            and not flow_schedule
        ):
            continue

        try:
            dist_area = _journey_spawn_area(polygon, walkable_area.polygon)
        except _INVALID_SPAWN_POLYGON as e:
            # Coordinates that make no valid polygon, such as a
            # self-intersecting one: the export check skips them too.
            print(f"Warning: Error processing distribution {dist_key}: {e}")
            continue

        if dist_area.is_empty:
            print(f"Warning: Distribution {dist_key} is outside walkable area")
            continue

        # dist_key already matches journey mapping keys.
        distribution_journeys = journeys_per_distribution.get(dist_key, [])

        if flow_schedule:
            has_flow_spawning = True

            max_radius = _get_max_agent_radius(params)
            max_capacity = _estimate_max_capacity(dist_area, max_radius)

            positions = jps.distribute_until_filled(
                polygon=dist_area,
                distance_to_agents=2 * max_radius,
                distance_to_polygon=max_radius,
                seed=distribution_seed(seed, dist_key, PURPOSE_FLOW_POSITIONS),
            )
            shuffle_rng = random.Random(
                distribution_seed(seed, dist_key, PURPOSE_FLOW_SHUFFLE)
            )
            shuffle_rng.shuffle(positions)

            for schedule_entry in flow_schedule:
                n_agents = schedule_entry["number"]
                flow_start_time, flow_end_time = _schedule_window(
                    schedule_entry, dist_key, simulation.delta_time()
                )
                flow_duration = flow_end_time - flow_start_time
                _check_flow_rate(dist_key, n_agents, flow_duration, max_capacity)

                flow_params = dict(params)
                flow_params["number"] = n_agents
                flow_params["use_flow_spawning"] = True
                flow_params["flow_start_time"] = flow_start_time
                flow_params["flow_end_time"] = flow_end_time

                frequency = flow_duration / n_agents
                agents_per_spawn = 1

                spawning_freqs_and_numbers.append([frequency, agents_per_spawn])
                num_agents_per_source.append(n_agents)
                starting_pos_per_source.append(list(positions))

                flow_distributions.append(
                    {
                        "dist_index": dist_index,
                        "dist_key": dist_key,
                        "source_id": len(flow_distributions),
                        "params": flow_params,
                        "start_time": flow_start_time,
                        "end_time": flow_end_time,
                        "journey_info": distribution_journeys,
                    }
                )

            if initial_n_agents > 0:
                immediate_params = dict(params)
                immediate_params["number"] = initial_n_agents
                immediate_params["use_flow_spawning"] = False
                immediate_spawn_distributions[dist_key] = {
                    "area": dist_area,
                    "params": immediate_params,
                    "distribution_journeys": distribution_journeys,
                }

            print(
                f"Flow spawning: {dist_key} - {sum(entry['number'] for entry in flow_schedule)} scheduled agents"
            )

        elif use_flow_spawning:
            has_flow_spawning = True

            max_radius = _get_max_agent_radius(params)
            max_capacity = _estimate_max_capacity(dist_area, max_radius)

            # Flow spawning: agents spawn over time so the full requested
            # count is valid even if it exceeds simultaneous capacity.
            if dist_mode == "by_number":
                n_agents = requested_n_agents
            else:  # by_percentage
                n_agents = _percentage_count(params, dist_area)

            if n_agents <= 0:
                print(f"Warning: No agents fit in distribution {dist_key}")
                continue

            # Get flow parameters
            flow_start_time = max(0, params.get("flow_start_time", 0))
            flow_end_time = max(flow_start_time + 0.1, params.get("flow_end_time", 10))
            flow_duration = flow_end_time - flow_start_time

            # Validate flow rate does not exceed area capacity
            _check_flow_rate(dist_key, n_agents, flow_duration, max_capacity)

            params["number"] = n_agents

            frequency = flow_duration / n_agents  # seconds between spawns
            agents_per_spawn = 1  # spawn 1 agent at a time for smooth flow

            spawning_freqs_and_numbers.append([frequency, agents_per_spawn])
            num_agents_per_source.append(n_agents)

            positions = jps.distribute_until_filled(
                polygon=dist_area,
                distance_to_agents=2 * max_radius,
                distance_to_polygon=max_radius,
                seed=distribution_seed(seed, dist_key, PURPOSE_POSITIONS),
            )
            shuffle_rng = random.Random(
                distribution_seed(seed, dist_key, PURPOSE_SHUFFLE)
            )
            shuffle_rng.shuffle(positions)
            starting_pos_per_source.append(positions)

            # Store distribution info for flow spawning
            flow_distributions.append(
                {
                    "dist_index": dist_index,
                    "dist_key": dist_key,
                    "source_id": len(flow_distributions),
                    "params": params,
                    "start_time": flow_start_time,
                    "end_time": flow_end_time,
                    "journey_info": distribution_journeys,
                }
            )

            print(
                f"Flow spawning: {dist_key} - {n_agents} agents over {flow_duration}s (freq: {frequency:.2f}s, rate: {1 / frequency:.2f} agents/s)"
            )

        else:
            # Store for immediate spawning
            immediate_spawn_distributions[dist_key] = {
                "polygon": polygon,
                "params": params,
                "area": dist_area,
                "distribution_journeys": distribution_journeys,
            }

    agent_counter_per_source = [0] * len(flow_distributions)

    # Initialize premovement tracking
    premovement_times = {}
    agent_distributions: dict[int, str] = {}
    has_premovement = False

    # Handle immediate spawning distributions (existing logic)
    fill_placement: dict[str, dict[str, int]] = {}
    seeded_positions = _seed_journey_areas(immediate_spawn_distributions, seed)
    for dist_key, spawn_data in immediate_spawn_distributions.items():
        try:
            spawn_params = spawn_data["params"]
            positions = seeded_positions[dist_key]
            _report_fill(
                fill_placement,
                dist_key,
                spawn_params,
                spawn_data["area"],
                len(positions),
            )

            all_positions.extend(positions)

            distribution_journeys = spawn_data["distribution_journeys"]

            # Check if this distribution uses premovement
            use_premovement = spawn_params.get("use_premovement", False)

            # Generate premovement times if enabled
            agent_premovement_times = None
            if use_premovement:
                has_premovement = True
                dist_type = spawn_params.get("premovement_distribution", "gamma")
                param_a = spawn_params.get("premovement_param_a")
                param_b = spawn_params.get("premovement_param_b")
                premovement_seed = spawn_params.get("premovement_seed")

                # Use custom parameters if provided, otherwise use presets
                dist_params = _premovement_params(dist_type, param_a, param_b)

                # Use distribution-specific seed or global seed
                if premovement_seed is None:
                    premovement_seed = distribution_seed(
                        seed, dist_key, PURPOSE_PREMOVEMENT
                    )

                distribution = create_premovement_distribution(
                    dist_type, dist_params, premovement_seed
                )
                agent_premovement_times = _offset_times(
                    distribution.sample(len(positions)), spawn_params, dist_key
                )
            else:
                _premovement_offset_unused(spawn_params, dist_key)

            # Sample per-agent radius and v0
            rng = np.random.RandomState(
                distribution_seed(seed, dist_key, PURPOSE_AGENT_VALUES)
            )
            sampled_radii, sampled_v0s = _sample_agent_values(
                spawn_params, len(positions), rng
            )

            if distribution_journeys:
                variant_weights, total_weight = _normalize_variant_weights(
                    distribution_journeys
                )

                # Calculate agent distribution using proportional allocation
                agent_assignments = []
                remaining_agents = len(positions)

                for i, variant_info in enumerate(distribution_journeys):
                    variant_data = variant_info["variant_data"]
                    variant_weight = (
                        variant_weights[i] if i < len(variant_weights) else 0.0
                    )

                    if i == len(distribution_journeys) - 1:
                        # Last variant gets all remaining agents to ensure exact total
                        variant_agents = remaining_agents
                    else:
                        # Calculate proportional assignment (rounded)
                        variant_agents = round(
                            (len(positions) * variant_weight) / total_weight
                        )
                        # Ensure we don't exceed remaining agents
                        variant_agents = min(variant_agents, remaining_agents)

                    if variant_agents > 0:
                        agent_assignments.append((variant_info, variant_agents))
                        remaining_agents -= variant_agents

                agent_index = 0
                for variant_info, variant_agents in agent_assignments:
                    variant_data = variant_info["variant_data"]
                    journey_key = variant_info.get("original_journey_id")
                    uses_direct_steering = bool(
                        direct_steering_info
                        and any(
                            stage in direct_steering_info
                            for stage in variant_data.get("actual_stages", [])
                        )
                    )

                    # Entry stage comes from the pre-segmented journey (never mixed DS + regular stages).
                    entry_stages = variant_data.get("entry_stages", [])
                    start_stage_key = next(
                        (
                            stage
                            for stage in entry_stages
                            if stage in stage_map and stage_map[stage] != -1
                        ),
                        None,
                    )

                    if start_stage_key:
                        for j in range(variant_agents):
                            if agent_index < len(positions):
                                pos = positions[agent_index]
                                agent_radius = float(sampled_radii[agent_index])
                                agent_v0 = float(sampled_v0s[agent_index])

                                # Use v0=0 if premovement is enabled, otherwise use sampled v0
                                actual_v0 = 0.0 if use_premovement else agent_v0
                                agent_journey_id = variant_data["id"]
                                agent_stage_id = stage_map[start_stage_key]
                                if (
                                    uses_direct_steering
                                    and global_ds_journey_id is not None
                                    and global_ds_stage_id is not None
                                ):
                                    agent_journey_id = global_ds_journey_id
                                    agent_stage_id = global_ds_stage_id

                                agent_params = create_agent_parameters(
                                    model_type=model_type,
                                    position=pos,
                                    params={"v0": actual_v0, "radius": agent_radius},
                                    global_params=global_parameters,
                                    journey_id=agent_journey_id,
                                    stage_id=agent_stage_id,
                                )

                                agent_id = _placing(simulation.add_agent, agent_params)
                                key = assign_spawn_key(
                                    spawn_keys, origin_counts, agent_id, INITIAL_ORIGIN
                                )
                                agent_distributions[agent_id] = dist_key
                                agent_radii[agent_id] = agent_radius

                                # Store premovement time if enabled
                                if (
                                    use_premovement
                                    and agent_premovement_times is not None
                                ):
                                    premovement_times[agent_id] = {
                                        "premovement_time": float(
                                            agent_premovement_times[agent_index]
                                        ),
                                        "position": pos,
                                        "desired_speed": agent_v0,
                                        "activated": False,
                                        "distribution": dist_key,
                                    }

                                # Record path-based direct steering state,
                                # seeded from the spawn key, not the JuPedSim id.
                                if direct_steering_info:
                                    path_state = build_agent_path_state(
                                        variant_data=variant_data,
                                        journey_key=journey_key,
                                        transitions=data.get("transitions", []),
                                        direct_steering_info=direct_steering_info,
                                        waypoint_routing=journey_data.get(
                                            "waypoint_routing", {}
                                        ),
                                        seed=seed,
                                        # Tracking only; spawn_key seeds the draws.
                                        # Without spawn_key they would be seeded
                                        # from this id again (#198).
                                        agent_id=agent_id,
                                        initial_position=(float(pos[0]), float(pos[1])),
                                        agent_radius=agent_radius,
                                        spawn_origin=dist_key,
                                        spawn_key=key,
                                    )
                                    if path_state:
                                        path_state["familiarity"] = spawn_params.get(
                                            "familiarity", "full"
                                        )
                                        path_state["entrance"] = spawn_params.get(
                                            "entrance"
                                        )
                                        path_state["no_known_exit"] = spawn_params.get(
                                            "no_known_exit"
                                        )
                                        agent_wait_info[agent_id] = path_state

                                agent_index += 1
                                current_agent_id += 1
            else:
                for idx, pos in enumerate(positions):
                    nearest_journey_id, nearest_stage_id = find_nearest_exit_journey(
                        pos
                    )

                    agent_radius = float(sampled_radii[idx])
                    agent_v0 = float(sampled_v0s[idx])

                    agent_params_dict = {
                        "radius": agent_radius,
                        "v0": 0.0 if use_premovement else agent_v0,
                    }

                    # A throttled exit is a direct-steering stage, which
                    # JuPedSim neither steers to nor removes at, so such an
                    # agent is steered there by the runtime instead (#434).
                    throttled_exit = throttled_exit_by_stage.get(nearest_stage_id)
                    if throttled_exit is not None:
                        nearest_journey_id = global_ds_journey_id
                        nearest_stage_id = global_ds_stage_id

                    agent_params = create_agent_parameters(
                        model_type=model_type,
                        position=pos,
                        params=agent_params_dict,
                        global_params=global_parameters,
                        journey_id=nearest_journey_id,
                        stage_id=nearest_stage_id,
                    )

                    agent_id = _placing(simulation.add_agent, agent_params)
                    key = assign_spawn_key(
                        spawn_keys, origin_counts, agent_id, INITIAL_ORIGIN
                    )
                    agent_distributions[agent_id] = dist_key
                    agent_radii[agent_id] = agent_radius
                    if throttled_exit is not None:
                        agent_wait_info[agent_id] = build_exit_path_state(
                            throttled_exit,
                            direct_steering_info,
                            seed,
                            key,
                            agent_radius=agent_radius,
                            familiarity=spawn_params.get("familiarity", "full"),
                            entrance=spawn_params.get("entrance"),
                            no_known_exit=spawn_params.get("no_known_exit"),
                        )

                    if use_premovement and agent_premovement_times is not None:
                        premovement_times[agent_id] = {
                            "premovement_time": float(agent_premovement_times[idx]),
                            "position": pos,
                            "desired_speed": agent_v0,
                            "activated": False,
                            "distribution": dist_key,
                        }
                    current_agent_id += 1

        except _AgentPlacementError as e:
            raise _insertion_error(dist_key, e) from e.__cause__

    spawning_info = {
        "has_flow_spawning": has_flow_spawning,
        "spawning_freqs_and_numbers": spawning_freqs_and_numbers,
        "starting_pos_per_source": starting_pos_per_source,
        "num_agents_per_source": num_agents_per_source,
        "agent_counter_per_source": agent_counter_per_source,
        "flow_distributions": flow_distributions,
        "model_type": model_type,
        "global_parameters": global_parameters,
        "stage_map": stage_map,
        "exit_to_journey": exit_to_journey,
        "exit_geometries": exit_geometries,
        "has_premovement": has_premovement,
        "fill_placement": fill_placement,
        "premovement_times": premovement_times,
        "agent_wait_info": agent_wait_info,
        "spawn_keys": spawn_keys,
        "origin_counts": origin_counts,
        "agent_distributions": agent_distributions,
        "transitions": data.get("transitions", []),
        "waypoint_routing": journey_data.get("waypoint_routing", {}),
        "global_ds_journey_id": global_ds_journey_id,
        "global_ds_stage_id": global_ds_stage_id,
    }

    return all_positions, agent_radii, spawning_info
