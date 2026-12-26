"""The exits agents take, against the exits their weighted journeys end at (#1050).

Every spawn area of this deck has two journeys, one per exit, split 6 to 2.
The hall and the two areas are those of ``test_allocation_preference``: from
``area_a`` the east door costs 0.85 times the west one, from ``area_b`` 0.95.
Without the allocation every agent would take the nearer east door.
"""

from __future__ import annotations

import contextlib
import csv
import io
import json
from collections import Counter

import pytest
import test_allocation_preference as hall
import test_rerouting_golden as golden

from pyfds_evac import cli
from pyfds_evac.config.parameters import REROUTE_INTERVAL_S
from pyfds_evac.core.route_graph import (
    RerouteConfig,
    RouteCostConfig,
    StageGraph,
    allocated_exit,
    free_nodes,
    hard_nodes,
    rank_routes,
    with_only_exits,
)
from pyfds_evac.core.scenario import load_scenario, run_scenario

WEST, EAST = 6, 2
SPLIT = {"west": WEST, "east": EAST}
SPAWN_HALF_M = 1.0
MODES = ["run_off", "run_on", "cli_off", "cli_default"]


def _area_box(centre):
    x, y = centre
    return hall.box(
        x - SPAWN_HALF_M, y - SPAWN_HALF_M, x + SPAWN_HALF_M, y + SPAWN_HALF_M
    )


def _deck(allocation: str | None = None, flow: bool = False, exit_extra=None) -> dict:
    base = hall.single_exit_scenario(exit_extra=exit_extra)
    raw = base.raw | {"walkable_area_wkt": base.walkable_area_wkt}
    del raw["journeys"], raw["transitions"]
    extra = {} if allocation is None else {"allocation": allocation}
    raw["journeys_v2"] = [
        {"id": f"to_{exit_id}", "sequence": [exit_id]} | extra for exit_id in SPLIT
    ]
    for name, centre in hall.AREA_CENTRES.items():
        dist = raw["distributions"][name]
        dist["coordinates"] = hall._coords(_area_box(centre))
        dist["parameters"]["number"] = WEST + EAST
        if flow:
            dist["parameters"] |= hall.FLOW
        dist["journey_weights"] = [
            {"journey_id": f"to_{exit_id}", "weight": n} for exit_id, n in SPLIT.items()
        ]
    return raw


def _reroute() -> RerouteConfig:
    return RerouteConfig(
        reevaluation_interval_s=REROUTE_INTERVAL_S,
        cost_config=RouteCostConfig.from_routing_params({}),
    )


def _run_api(path, rerouting: bool) -> tuple[list[dict], list[dict]]:
    config = _reroute() if rerouting else None
    with contextlib.redirect_stdout(io.StringIO()):
        result = run_scenario(
            load_scenario(str(path)), seed=hall.SEED, reroute_config=config
        )
    try:
        return list(result.exit_history or []), list(result.route_history or [])
    finally:
        result.cleanup()


def _rows(path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _run_cli(path, tmp_path, monkeypatch, *flags) -> tuple[list[dict], list[dict]]:
    exits, routes = tmp_path / "exits.csv", tmp_path / "routes.csv"
    argv = ["pyfds-evac", "--scenario", str(path), "--seed", str(hall.SEED)]
    argv += ["--output-exit-history", str(exits), *flags]
    if "--no-enable-rerouting" not in flags:
        argv += ["--output-route-history", str(routes)]
    monkeypatch.setattr("sys.argv", argv)
    monkeypatch.chdir(tmp_path)
    assert cli.main() == 0
    return _rows(exits), _rows(routes)


def _run(mode: str, raw: dict, tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    if mode.startswith("run"):
        return _run_api(path, mode == "run_on")
    flags = ["--no-enable-rerouting"] if mode == "cli_off" else []
    return _run_cli(path, tmp_path, monkeypatch, *flags)


def _exits(history: list[dict]) -> Counter:
    return Counter(row["exit_id"] for row in history)


@pytest.mark.parametrize("flow", [False, True], ids=["initial", "flow"])
@pytest.mark.parametrize("mode", MODES)
def test_hard_journeys_give_the_weighted_exits(mode, flow, tmp_path, monkeypatch):
    history, routes = _run(mode, _deck("hard", flow), tmp_path, monkeypatch)
    if not flow:
        assert _exits(history) == {"west": 2 * WEST, "east": 2 * EAST}
    # Flow agents draw their journey, so the split is not exact; without
    # the allocation it is 16 to the east and none to the west.
    assert _exits(history).total() == 2 * (WEST + EAST)
    assert _exits(history)["west"] > 0
    assert routes == []


@pytest.mark.parametrize("mode", ["run_off", "cli_off"])
def test_without_rerouting_the_drawn_exits_stand(mode, tmp_path, monkeypatch):
    history, routes = _run(mode, _deck(), tmp_path, monkeypatch)
    assert _exits(history) == {"west": 2 * WEST, "east": 2 * EAST}
    assert routes == []


@pytest.mark.parametrize("mode", ["run_on", "cli_default"])
def test_a_preference_is_left_only_with_a_row(mode, tmp_path, monkeypatch):
    """area_a's west agents leave (0.85 < 0.9), area_b's stay (0.95)."""
    history, routes = _run(mode, _deck(), tmp_path, monkeypatch)
    assert _exits(history) == {"west": WEST, "east": WEST + 2 * EAST}
    assert [(r["old_exit"], r["new_exit"], r["reason"]) for r in routes] == [
        ("west", "east", "allocation_preference")
    ] * WEST
    for row in routes:
        assert 0 < float(row["new_cost"]) < 0.9 * float(row["old_cost"])


def test_a_smoke_blind_run_keeps_the_drawn_exits(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps(_deck()), encoding="utf-8")
    with contextlib.redirect_stdout(io.StringIO()):
        result = run_scenario(
            load_scenario(str(path)), seed=hall.SEED, smoke_blind=True
        )
    try:
        assert _exits(result.exit_history) == {"west": 2 * WEST, "east": 2 * EAST}
    finally:
        result.cleanup()


def test_a_closed_drawn_exit_is_left_without_rerouting(tmp_path, monkeypatch):
    raw = _deck(exit_extra={"west": {"closed_after_s": 0.0}})
    history, _ = _run("run_off", raw, tmp_path, monkeypatch)
    assert _exits(history) == {"east": 2 * (WEST + EAST)}


@pytest.mark.parametrize("mode", ["run_off", "run_on"])
def test_a_hard_agent_keeps_an_exit_closing_mid_run(mode, tmp_path, monkeypatch):
    raw = _deck("hard", exit_extra={"west": {"closed_after_s": 20.0}})
    _, routes = _run(mode, raw, tmp_path, monkeypatch)
    assert routes == []


@pytest.mark.parametrize("mode", ["explore", "return", "default_route"])
def test_a_hard_agent_that_knows_only_a_rival_does_not_take_it(
    mode, tmp_path, monkeypatch
):
    """Every agent knows the east exit only; the west ones may not use it."""
    raw = _deck("hard")
    for dist in raw["distributions"].values():
        dist["parameters"] |= {
            "familiarity": "discovery",
            "entrance": "east",
            "no_known_exit": mode,
        }
    history, _ = _run("run_on", raw, tmp_path, monkeypatch)
    west = 2 * WEST if mode == "default_route" else 0
    assert _exits(history) == Counter(east=2 * EAST) + Counter(west=west)


def test_a_replayed_exit_outranks_a_hard_journey(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps(_deck("hard")), encoding="utf-8")
    replay = {("initial", n): "east" for n in range(2 * (WEST + EAST))}
    with contextlib.redirect_stdout(io.StringIO()):
        result = run_scenario(
            load_scenario(str(path)), seed=hall.SEED, replay_exits=replay
        )
    try:
        assert _exits(result.exit_history) == {"east": 2 * (WEST + EAST)}
    finally:
        result.cleanup()


def test_smoke_does_not_offer_a_hard_agent_another_exit():
    stages = {
        "west": {"polygon": golden._box(-20, 0), "stage_type": "exit"},
        "east": {"polygon": golden._box(20, 0), "stage_type": "exit"},
    }
    spawn = {"D0": {"coordinates": list(golden._box(0, 0).exterior.coords)}}
    transitions = [{"from": "D0", "to": exit_id} for exit_id in stages]
    graph = StageGraph.from_scenario(stages, transitions, spawn)
    smoke = golden.ArmField({"west": 0.6})
    ranked = {
        g: [rc.exit_id for rc in rank_routes(gr, "D0", 5.0, 0.0, smoke, None, golden._gate())]
        for g, gr in {"all": graph, "hard": with_only_exits(graph, ["west"])}.items()
    }  # fmt: skip
    assert ranked == {"all": ["east", "west"], "hard": ["west"]}
    assert [e.target for e in graph.edges["D0"]] == ["west", "east"]


def test_allocated_exit_is_the_one_a_resolved_journey_ends_at():
    exits = {"A", "B"}
    assert allocated_exit("D", {"D": [("C", 100)], "C": [("A", 100)]}, exits) == "A"
    # A branch the journey leaves open, a loop and a dead end allocate nothing.
    assert allocated_exit("D", {"D": [("A", 50), ("B", 50)]}, exits) is None
    assert allocated_exit("D", {"D": [("C", 100)], "C": [("D", 100)]}, exits) is None
    assert allocated_exit("D", {"D": [("C", 100)]}, exits) is None


def test_one_hard_journey_makes_its_spawn_area_hard():
    raw = {
        "distributions": {"D0": {}, "D1": {}},
        "journeys": [
            {"id": "j", "stages": ["D0", "A"], "allocation": "hard"},
            {"id": "k", "stages": ["D0", "B"]},
            {"id": "m", "stages": ["D1", "B"]},
        ],
    }
    assert hard_nodes(raw) == {"D0"}


# ── "allocation": "free": the drawn routes without an allocated exit (#1052) ──


@pytest.mark.parametrize("flow", [False, True], ids=["initial", "flow"])
@pytest.mark.parametrize("mode", MODES)
def test_free_journeys_leave_the_exit_to_the_route_cost(
    mode, flow, tmp_path, monkeypatch
):
    """The east door is nearer from both areas, whatever the weights say."""
    history, routes = _run(mode, _deck("free", flow), tmp_path, monkeypatch)
    assert _exits(history) == {"east": 2 * (WEST + EAST)}
    assert routes == []


@pytest.mark.parametrize("mode", ["run_off", "run_on"])
def test_free_offers_no_exit_that_is_not_drawn(mode, tmp_path, monkeypatch):
    """Both journeys end at the west door; the nearer east one is no rival."""
    raw = _deck("free")
    for journey in raw["journeys_v2"]:
        journey["sequence"] = ["west"]
    history, routes = _run(mode, raw, tmp_path, monkeypatch)
    assert _exits(history) == {"west": 2 * (WEST + EAST)}
    assert routes == []


@pytest.mark.parametrize("other", ["hard", "preference", None])
def test_a_spawn_area_mixing_free_with_another_allocation_is_refused(
    other, tmp_path, monkeypatch
):
    raw = _deck("free")
    raw["journeys_v2"][1].pop("allocation")
    if other is not None:
        raw["journeys_v2"][1]["allocation"] = other
    with pytest.raises(ValueError, match="area_a.*to_west.*to_east"):
        _run("run_off", raw, tmp_path, monkeypatch)


def test_free_is_read_from_the_old_journeys_format():
    raw = {
        "distributions": {"D0": {}, "D1": {}},
        "journeys": [
            {"id": "j", "stages": ["D0", "A"], "allocation": "free"},
            {"id": "k", "stages": ["D0", "B"], "allocation": "free"},
            {"id": "m", "stages": ["D1", "B"], "allocation": "hard"},
        ],
    }
    assert set(free_nodes(raw)) == {"D0"}
    assert hard_nodes(raw) == {"D1"}


def _shared_checkpoint_deck() -> dict:
    """Both areas pass checkpoint c; only area_b's journey goes on to the east."""
    raw = _deck()
    raw["checkpoints"] = {"c": {"coordinates": hall._coords(_area_box((15.0, 5.0)))}}
    raw["journeys_v2"] = [
        {"id": "to_west", "sequence": ["c", "west"], "allocation": "free"},
        {"id": "to_east", "sequence": ["c", "east"], "allocation": "free"},
    ]
    for name, journey in (("area_a", "to_west"), ("area_b", "to_east")):
        raw["distributions"][name]["journey_weights"] = [
            {"journey_id": journey, "weight": 1}
        ]
    return raw


@pytest.mark.parametrize("mode", ["run_off", "run_on"])
def test_free_ignores_exits_drawn_for_another_area_only(mode, tmp_path, monkeypatch):
    raw = _shared_checkpoint_deck()
    history, routes = _run(mode, raw, tmp_path, monkeypatch)
    assert _exits(history) == {"west": WEST + EAST, "east": WEST + EAST}
    assert routes == []


def test_a_mix_with_free_is_refused_at_load(tmp_path):
    raw = _deck("free")
    raw["journeys_v2"][1]["allocation"] = "hard"
    path = tmp_path / "config.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="area_a.*to_west.*to_east"):
        load_scenario(str(path))


@pytest.mark.parametrize("mode", ["run_off", "run_on"])
def test_free_journeys_that_reach_no_exit_offer_none(mode, tmp_path, monkeypatch):
    """area_a's journey stops at c, from where only area_b's goes to the east."""
    raw = _shared_checkpoint_deck()
    raw["journeys_v2"][0]["sequence"] = ["c"]
    history, _ = _run(mode, raw, tmp_path, monkeypatch)
    assert _exits(history) == {"east": WEST + EAST}
