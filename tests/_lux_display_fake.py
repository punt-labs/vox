"""``FakeDisplay`` -- a lux window that says how large the user's text is."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, cast, final

from punt_lux.client.rest_transport import HubUnavailableError
from punt_lux.wire.model.geometry import Rect
from punt_lux.wire.model.painted_geometry import ElementGeometry, FrameGeometry
from punt_lux.wire.operations import OpError, ThemeState, WindowSettings
from punt_lux.wire.operations.query_geometry import GeometryPresent
from punt_lux.wire.operations.query_inspection import InspectedElement, SceneInspection

if TYPE_CHECKING:
    from punt_lux.wire.operations import ThemeName
    from punt_lux.wire.operations.inspect_scope import InspectScope


class NothingPainted:
    """The part of a ``scene`` accessor that tells what lux painted: nothing yet."""

    async def inspect(self, scene_id: str, facts: InspectScope) -> OpError:
        """Refuse, as lux does for a scene it does not have."""
        return OpError(code="not_found", reason=f"scene {scene_id!r} not found")


@final
class FakeDisplay:
    """The ``display`` accessor of a ``LuxClient`` stand-in."""

    def __init__(self, font_scale: float = 1.0) -> None:
        self.font_scale = font_scale
        self.theme: ThemeName = "dark"
        self.desktop_scale = 1.0
        self.frame_width = 688.0
        self.refusal: OpError | None = None
        self.down = False
        self.asked = 0
        # Cleared by a test whose window is slow to answer.
        self.answers = asyncio.Event()
        self.answers.set()

    async def get_window(self) -> WindowSettings | OpError:
        """Return the window's settings, or fail as the test asked."""
        self.asked += 1
        await self.answers.wait()
        if self.down:
            raise HubUnavailableError("luxd is not running")
        return self.refusal or WindowSettings(
            opacity=1.0, font_scale=self.font_scale, decorated=True, fps_idle=30.0
        )

    async def get_theme(self) -> ThemeState | OpError:
        """Return the user's theme, or fail as the test asked."""
        if self.down:
            raise HubUnavailableError("luxd is not running")
        return self.refusal or ThemeState(theme=self.theme, available=["dark", "light"])

    def paint(
        self, scene_id: str, drawings: Sequence[Mapping[str, object]]
    ) -> SceneInspection:
        """Return what lux reports of ``drawings`` once they are on the screen."""
        enlarged = self.font_scale * self.desktop_scale
        elements = {
            str(drawing["id"]): ElementGeometry(
                Rect(0, 0, cast("int", drawing["width"]) * enlarged, 50), 1, 1
            )
            for drawing in drawings
        }
        frame = FrameGeometry(Rect(0, 0, self.frame_width, 932), 1)
        return SceneInspection(
            scene_id=scene_id,
            elements=[
                InspectedElement(id=str(d["id"]), kind="draw", resolved_props=dict(d))
                for d in drawings
            ],
            geometry=GeometryPresent(frame=frame, elements=elements),
        )
