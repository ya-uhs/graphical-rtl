"""`grtl setup`: changing draw.io's settings without harming them. (Starting the real
app is not tested here.)"""

from __future__ import annotations

import json
from typing import Any

import pytest

from graphical_rtl.setup import merge_configuration, merge_settings
from graphical_rtl.sync import SyncError


OTHER: dict[str, Any] = {"title": {"main": "Mine"}, "entries": [{"id": "mine", "libs": []}]}


def test_configuration_is_merged() -> None:
    old = json.dumps({"defaultAdaptiveColors": "auto", "libraries": [OTHER], "名前": "値"})
    new = json.loads(merge_configuration(old))
    assert new["defaultAdaptiveColors"] == "auto" and new["名前"] == "値"
    assert new["libraries"][0] == OTHER and new["libraries"][1]["entries"][0]["id"] == "grtl"
    assert merge_configuration(json.dumps(new)) == json.dumps(new, ensure_ascii=False)  # once
    assert json.loads(merge_configuration(json.dumps(new), add=False)) == json.loads(old)


def test_settings_are_merged() -> None:
    old = json.dumps({"language": "ja", "libraries": "general;uml;electrical"})
    new = json.loads(merge_settings(old))
    assert new == {"language": "ja", "libraries": "grtl;general;uml;electrical"}
    assert json.loads(merge_settings(json.dumps(new))) == new
    assert json.loads(merge_settings(json.dumps(new), add=False)) == json.loads(old)
    assert json.loads(merge_settings(None))["libraries"].startswith("grtl;general;")


@pytest.mark.parametrize("bad", ["{not json", "[]", '"x"', '{"libraries": "x"}'])
def test_unexpected_settings_are_left_alone(bad: str) -> None:
    with pytest.raises(SyncError, match="nothing was changed"):
        merge_configuration(bad)
