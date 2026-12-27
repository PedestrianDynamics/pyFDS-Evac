"""A journey that cannot be walked as written is refused at load."""

from __future__ import annotations

import contextlib
import io
import json

import pytest
from shapely.geometry import box

from pyfds_evac.core.scenario import load_scenario, run_scenario

A, B, C, LEFT, RIGHT = "a", "b", "c", "left", "right"


def _area(*bounds: float) -> dict:
    return {
        "type": "polygon",
        "coordinates": [list(p) for p in box(*bounds).exterior.coords],
    }


def _deck(sequence: list[str], weights: list[dict] | None = None) -> dict:
    """A 30 m corridor; C covers the same area as A."""
    start = _area(3, 3, 7, 7)
    start["parameters"] = {"number": 5, "radius": 0.15, "use_premovement": False}
    start["journey_weights"] = weights or [{"journey_id": "j", "weight": 100}]
    return {
        "config": {
            "simulation_settings": {"simulationParams": {"max_simulation_time": 120}}
        },
        "walkable_area_wkt": box(0, 0, 30, 10).wkt,
        "exits": {LEFT: _area(0, 4, 1, 6), RIGHT: _area(29, 4, 30, 6)},
        "checkpoints": {
            A: _area(9, 4, 11, 6),
            B: _area(19, 4, 21, 6),
            C: _area(9, 4, 11, 6),
        },
        "distributions": {"start": start},
        "zones": {},
        "journeys_v2": [{"id": "j", "sequence": sequence, "allocation": "hard"}],
    }


def _load(tmp_path, deck: dict):
    path = tmp_path / "config.json"
    path.write_text(json.dumps(deck))
    return load_scenario(str(path))


def test_a_repeated_stage_is_refused(tmp_path):
    with pytest.raises(ValueError, match="'j' visits 'a' more than once"):
        _load(tmp_path, _deck([A, B, A, LEFT]))


def test_an_unknown_stage_is_refused(tmp_path):
    with pytest.raises(ValueError, match="'j' names 'nope', which is neither"):
        _load(tmp_path, _deck(["nope", RIGHT]))


def test_an_exit_before_the_end_is_refused(tmp_path):
    with pytest.raises(ValueError, match="'j' goes on after the exit 'left'"):
        _load(tmp_path, _deck([A, LEFT, B, RIGHT]))


def test_checkpoints_under_their_old_key_are_known(tmp_path):
    deck = _deck([A, B, RIGHT])
    deck["waiting_polygons"] = deck.pop("checkpoints")
    _load(tmp_path, deck)


def test_a_weight_for_an_unknown_journey_is_refused(tmp_path):
    deck = _deck([A, RIGHT], [{"journey_id": "k", "weight": 100}])
    with pytest.raises(ValueError, match="'start'.*'k', which journeys_v2 does not"):
        _load(tmp_path, deck)


def test_entries_that_place_no_agents_are_not_checked(tmp_path):
    weights = [{"journey_id": "j", "weight": 100}, {"journey_id": "k", "weight": 0}]
    deck = _deck([A, RIGHT], weights)
    deck["journeys_v2"].append({"id": "unused", "sequence": ["nope", "nope"]})
    _load(tmp_path, deck)


def test_a_second_checkpoint_walks_the_way_there_and_back(tmp_path):
    """The remedy the error names: agents reach B before they leave on the left."""
    scenario = _load(tmp_path, _deck([A, B, C, LEFT]))
    furthest: dict[int, float] = {}
    with contextlib.redirect_stdout(io.StringIO()):
        result = run_scenario(scenario, seed=1)
    for row in result.trajectory_dataframe().itertuples():
        furthest[row.id] = max(furthest.get(row.id, 0.0), row.x)
    assert result.success
    assert len(furthest) == 5
    assert min(furthest.values()) > 15.0  # past the middle between A and B
