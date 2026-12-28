"""Tests for the tab bar and for which tab each scene names."""

from __future__ import annotations

import pytest
from punt_lux.wire.operations import RenderRequest

from punt_vox.daemon.music_player.tab_bar import TabBar, TabSelection
from punt_vox.daemon.music_player.wire import MusicTab, MusicTopic

_ROW: dict[str, object] = {"kind": "text", "id": "row", "content": "x"}


def _scene(*tabs: MusicTab) -> RenderRequest:
    bar = TabBar(tuple((tab, (_ROW,)) for tab in tabs)).to_dict()
    return RenderRequest(scene_id="vox.music", elements=[_ROW, bar])


def _named(request: RenderRequest) -> object:
    return request.elements[1]["active_tab"]


def test_every_tab_has_an_id_a_constant_label_and_its_children() -> None:
    bar = TabBar(((MusicTab.MUSIC, (_ROW,)),)).to_dict()
    assert bar["tabs"] == [{"id": "music", "label": "Music", "children": [_ROW]}]


def test_voxd_is_told_of_every_tab_change() -> None:
    bar = TabBar(((MusicTab.MUSIC, ()),)).to_dict()
    assert bar["handlers"] == [{"event": "tab_changed", "publish": ["music.tab"]}]
    assert "music.tab" in set(MusicTopic)


def test_every_scene_names_a_tab_and_keeps_the_rest() -> None:
    scene = _scene(MusicTab.MUSIC)
    named = TabSelection().name_in(scene)
    assert _named(named) == "music"
    assert named.elements[0] == _ROW
    assert named.scene_id == scene.scene_id


def test_naming_a_tab_leaves_the_given_scene_alone() -> None:
    scene = _scene(MusicTab.MUSIC)
    before = scene.elements[1].copy()
    TabSelection().name_in(scene)
    assert scene.elements[1] == before


def test_a_scene_without_the_bar_is_a_defect() -> None:
    with pytest.raises(StopIteration):
        TabSelection().name_in(RenderRequest(scene_id="s", elements=[_ROW]))
