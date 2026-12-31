"""Tests for ``ProgramHandlerSet`` -- the program and music wire roster."""

from __future__ import annotations

from typing import TYPE_CHECKING

from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore
from punt_vox.daemon.programs.handler_set import ProgramHandlerSet
from punt_vox.daemon.programs.library import MusicLibrary
from punt_vox.daemon.programs.on_handler import OnHandler

from .conftest import QuietProducer, make_service

if TYPE_CHECKING:
    from pathlib import Path

_WIRE_TYPES = {
    "program_on",
    "program_stop",
    "program_next",
    "program_prev",
    "program_pause",
    "program_resume",
    "program_skip_back",
    "program_skip_forward",
    "program_settings",
    "program_select",
    "program_list",
    "program_show",
    "program_status",
    "music_new",
    "music_manifest",
    "music_remove",
}


def _handler_set(tmp_path: Path) -> ProgramHandlerSet:
    service = make_service(tmp_path)
    library = MusicLibrary(
        service.catalog, FilesystemProgramStore(tmp_path), tmp_path, QuietProducer()
    )
    return ProgramHandlerSet(service, library)


class TestRoutes:
    def test_every_wire_type_is_routed(self, tmp_path: Path) -> None:
        assert set(_handler_set(tmp_path).routes()) == _WIRE_TYPES

    def test_music_on_reaches_creation_through_the_on_handler(
        self, tmp_path: Path
    ) -> None:
        assert isinstance(_handler_set(tmp_path).routes()["program_on"], OnHandler)
