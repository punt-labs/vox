"""The approved design's numbers, and how to read a drawing in its pixels.

The design was drawn at a text size of 15.4 points. Lux multiplies every length in a
drawing by the text size over its default of 10.5 points.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import cast

from punt_vox.daemon.music_player.window_look import WindowLook
from punt_vox.daemon.music_player.window_size import WindowSize

ENLARGED = 15.4 / 10.5
SIZE = WindowSize(ENLARGED)
LOOK = WindowLook(SIZE)
# Lux leaves this between two elements under each other, in drawing units.
GAP = 6
# In the controls' drawing the play button ends above this, and no setting does.
_FIRST_LINE = 85

type Drawing = dict[str, object]


@dataclass(frozen=True, slots=True)
class Place:
    """Where the design puts everything from the bar down to the speed."""

    bar: tuple[float, float, float, float]
    times: tuple[float, float]  # the left edge of the first, the right of the second
    times_top: float
    previous: tuple[float, float, float, float]
    play: tuple[float, float, float, float]
    following: tuple[float, float, float, float]
    speed: tuple[float, float]  # its middle and its top
    height: float
    back: tuple[float, float]  # the middles of the two skips
    forward: tuple[float, float]
    shuffle: tuple[float, float, float, float]
    repeat: tuple[float, float, float, float]
    slower: tuple[float, float, float, float]
    faster: tuple[float, float, float, float]


PLACE = Place(
    bar=(0, 26, 312, 30),
    times=(0, 309),
    times_top=38,
    previous=(8, 98, 30, 118),
    play=(130, 82, 182, 134),
    following=(282, 98, 304, 118),
    speed=(264, 171),
    height=210,
    back=(83, 108),
    forward=(229, 108),
    shuffle=(0, 169, 36, 195),
    repeat=(57, 169, 89, 195),
    slower=(217, 182, 227, 182),
    faster=(301, 177, 311, 187),
)


def inside(elements: list[Drawing]) -> Iterator[Drawing]:
    """Yield every element of a scene, those in groups and tabs included."""
    for element in elements:
        yield element
        yield from inside(cast("list[Drawing]", element.get("children", [])))
        yield from inside(cast("list[Drawing]", element.get("tabs", [])))


def find(elements: list[Drawing], element_id: str) -> Drawing:
    """Return the element of a scene that has ``element_id``."""
    return next(e for e in inside(elements) if e.get("id") == element_id)


def commands(drawing: Drawing) -> list[dict[str, object]]:
    """Return the shapes and texts of ``drawing``."""
    return cast("list[dict[str, object]]", drawing["commands"])


def transport_controls(regions: list[dict[str, object]]) -> list[object]:
    """Return which controls of the track can be clicked; the settings always can."""
    of_the_track = {"prev", "back", "pause", "resume", "forward", "next"}
    return [region["id"] for region in regions if region["id"] in of_the_track]


def transport(
    drawing: Drawing, *, enlarged: float = ENLARGED
) -> tuple[list[Drawing], list[Drawing], list[Drawing]]:
    """Return the shapes of Previous, of the play button and of Next.

    The settings are on the lines under these, and the two skips are text.
    """
    shapes = [c for c in commands(drawing) if c["cmd"] != "text"]
    first = [s for s in shapes if box([s], enlarged=enlarged)[3] < _FIRST_LINE]
    return first[:2], first[2:-2], first[-2:]


def box(
    shapes: list[dict[str, object]], top: float = 0, *, enlarged: float = ENLARGED
) -> tuple[float, ...]:
    """Return the edges around ``shapes`` in pixels, ``top`` units lower."""
    points = [
        cast("list[float]", shape[key])
        for shape in shapes
        for key in ("min", "max", "p1", "p2", "p3")
        if key in shape
    ]
    for shape in shapes:
        points += cast("list[list[float]]", shape.get("points", []))
        if "radius" in shape:
            x, y = cast("list[float]", shape["center"])
            radius = cast("float", shape["radius"])
            points += [[x - radius, y - radius], [x + radius, y + radius]]
    xs, ys = zip(*points, strict=True)
    return tuple(
        edge * enlarged for edge in (min(xs), min(ys) + top, max(xs), max(ys) + top)
    )


def corner(
    text: dict[str, object], top: float = 0, *, enlarged: float = ENLARGED
) -> tuple[float, float]:
    """Return the top left corner of a drawn text in pixels."""
    x, y = cast("list[float]", text["pos"])
    return x * enlarged, (y + top) * enlarged
