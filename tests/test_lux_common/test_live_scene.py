"""Tests for :mod:`punt_vox.core.lux_common.live_scene`.

``LiveScene`` holds whether the user has the window open (``_previous`` is the
render on screen, ``None`` while closed). Each modeled property is pinned by one
test of the same name:

- ``starts_closed`` -- a new scene's window is closed.
- ``closed_plan_pushes_nothing`` -- while closed, ``plan`` puts nothing on the wire.
- ``install_opens`` -- ``install`` (the user's click) opens the window.
- ``identical_render_is_no_push`` -- an unchanged render pushes nothing.
- ``changed_value_patches`` -- a moved value patches only that element.
- ``changed_child_value_patches_child`` -- a moved value inside a group patches
  the child, never the group's roster.
- ``roster_change_reinstalls`` -- an added or removed element installs again.
- ``shell_change_reinstalls`` -- a changed scene id, title, layout, or frame
  spec installs again, since none has a patch seam.
- ``explicit_install_always_installs`` -- ``install`` installs even when the
  render is identical.
- ``explicit_install_arms`` -- after ``install`` the next ``plan`` can patch.
- ``close_stops_every_push`` -- after ``close`` no plan reaches the wire.
- ``reassert_installs_only_when_open`` -- a correction never opens the window.
- ``retract_steps_back`` -- after an uncertain push the next diff is taken
  against the last confirmed render.
- ``retract_of_the_opening_push_closes`` -- with nothing confirmed, the window
  is closed, never reinstalled.
"""

from __future__ import annotations

import pytest
from punt_lux.wire.operations import FrameSpec, RenderRequest

from punt_vox.core.lux_common.live_scene import LiveScene
from punt_vox.core.lux_common.scene_push import InstallScene, NoPush, PatchScene


def _scene(
    *elements: dict[str, object],
    scene_id: str = "vox.music",
    title: str = "Music",
    # Absence is lux's own contract here: no frame spec means the default frame.
    frame: FrameSpec | None = None,
) -> RenderRequest:
    return RenderRequest(
        scene_id=scene_id,
        elements=list(elements),
        title=title,
        frame=frame,
    )


def _text(element_id: str, content: str) -> dict[str, object]:
    return {"kind": "text", "id": element_id, "content": content}


def _row(label: str) -> dict[str, object]:
    return {
        "kind": "group",
        "id": "row",
        "children": [{"kind": "button", "id": "row.go", "label": label}],
    }


def test_starts_closed() -> None:
    assert not LiveScene().is_open


def test_closed_plan_pushes_nothing() -> None:
    assert isinstance(LiveScene().plan(_scene(_text("a", "1"))), NoPush)


def test_install_opens() -> None:
    live = LiveScene()
    live.install(_scene(_text("a", "1")))
    assert live.is_open


def test_identical_render_is_no_push() -> None:
    live = LiveScene()
    live.install(_scene(_text("a", "1")))
    assert isinstance(live.plan(_scene(_text("a", "1"))), NoPush)


def test_changed_value_patches() -> None:
    live = LiveScene()
    live.install(_scene(_text("a", "1"), _text("b", "2")))
    push = live.plan(_scene(_text("a", "9"), _text("b", "2")))
    assert isinstance(push, PatchScene)
    assert [(patch.element_id, patch.fields) for patch in push.patches.patches] == [
        ("a", {"content": "9"})
    ]


def test_changed_child_value_patches_child() -> None:
    live = LiveScene()
    live.install(_scene(_row("Play")))
    push = live.plan(_scene(_row("Pause")))
    assert isinstance(push, PatchScene)
    # The whole sequence: one patch on the child, none on the group's roster.
    assert [(patch.element_id, patch.fields) for patch in push.patches.patches] == [
        ("row.go", {"label": "Pause"})
    ]


# Every surviving element keeps its value, so the roster is the only change.
@pytest.mark.parametrize(
    ("before", "after"),
    [
        pytest.param(
            _scene(_text("a", "1")),
            _scene(_text("a", "1"), _text("b", "2")),
            id="added",
        ),
        pytest.param(
            _scene(_text("a", "1"), _text("b", "2")),
            _scene(_text("a", "1")),
            id="removed",
        ),
    ],
)
def test_roster_change_reinstalls(before: RenderRequest, after: RenderRequest) -> None:
    live = LiveScene()
    live.install(before)
    assert isinstance(live.plan(after), InstallScene)


_ELEMENTS: list[dict[str, object]] = [_text("a", "1")]


@pytest.mark.parametrize(
    ("before", "after"),
    [
        pytest.param(
            _scene(*_ELEMENTS),
            _scene(*_ELEMENTS, title="Other"),
            id="title",
        ),
        pytest.param(
            _scene(*_ELEMENTS, frame=FrameSpec(size=(10, 10))),
            _scene(*_ELEMENTS, frame=FrameSpec(size=(20, 20))),
            id="frame",
        ),
        pytest.param(
            _scene(*_ELEMENTS),
            _scene(*_ELEMENTS, scene_id="vox.other"),
            id="scene_id",
        ),
        pytest.param(
            _scene(*_ELEMENTS),
            RenderRequest(
                scene_id="vox.music",
                elements=list(_ELEMENTS),
                title="Music",
                layout="rows",
            ),
            id="layout",
        ),
    ],
)
def test_shell_change_reinstalls(before: RenderRequest, after: RenderRequest) -> None:
    live = LiveScene()
    live.install(before)
    assert isinstance(live.plan(after), InstallScene)


def test_explicit_install_always_installs() -> None:
    live = LiveScene()
    request = _scene(_text("a", "1"))
    live.plan(request)
    assert isinstance(live.install(request), InstallScene)


def test_explicit_install_arms() -> None:
    live = LiveScene()
    live.install(_scene(_text("a", "1")))
    assert isinstance(live.plan(_scene(_text("a", "2"))), PatchScene)


def test_close_stops_every_push() -> None:
    live = LiveScene()
    live.install(_scene(_text("a", "1")))
    live.close()
    assert isinstance(live.plan(_scene(_text("a", "2"))), NoPush)


def test_reassert_installs_only_when_open() -> None:
    live = LiveScene()
    request = _scene(_text("a", "1"))
    closed = live.reassert(request)
    live.install(request)
    assert (type(closed), type(live.reassert(request))) == (NoPush, InstallScene)


def test_retract_steps_back() -> None:
    live = LiveScene()
    live.install(_scene(_text("a", "1")))
    live.plan(_scene(_text("a", "2")))
    live.retract()
    push = live.plan(_scene(_text("a", "2")))
    assert isinstance(push, PatchScene)


def test_retract_of_the_opening_push_closes() -> None:
    live = LiveScene()
    live.install(_scene(_text("a", "1")))
    live.retract()
    assert not live.is_open
