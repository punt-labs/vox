"""Tests for ``ProgramHandlerSet`` -- the program and music wire roster."""

from __future__ import annotations

from typing import TYPE_CHECKING

from punt_vox.daemon.programs.handler_set import ProgramHandlerSet
from punt_vox.daemon.programs.library import MusicLibrary
from punt_vox.daemon.programs.on_handler import CreateHandler

from .conftest import make_service

if TYPE_CHECKING:
    from pathlib import Path

_WIRE_TYPES = {
    "program_create",
    "program_stop",
    "program_next",
    "program_prev",
    "program_pause",
    "program_resume",
    "program_back",
    "program_forward",
    "program_settings",
    "program_play",
    "program_list",
    "program_show",
    "program_status",
    "program_get",
    "program_remove",
}


def _handler_set(tmp_path: Path) -> ProgramHandlerSet:
    service = make_service(tmp_path)
    return ProgramHandlerSet(service, MusicLibrary(service.catalog, tmp_path))


class TestRoutes:
    def test_every_wire_type_is_routed(self, tmp_path: Path) -> None:
        assert set(_handler_set(tmp_path).routes()) == _WIRE_TYPES

    def test_create_reaches_creation_through_its_handler(self, tmp_path: Path) -> None:
        routes = _handler_set(tmp_path).routes()
        assert isinstance(routes["program_create"], CreateHandler)
