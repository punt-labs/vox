"""Tests for the ``SourceSlot`` protocol.

Domain signals hold the active source through this role. The single-writer
channel is the slot the daemon wires in, so these tests pin that it fills the
role: what is retargeted through the protocol is what the slot then reads.
"""

from __future__ import annotations

from punt_vox.daemon.programs.control_channel import ControlChannel
from punt_vox.daemon.programs.idle_playback import IdlePlayback
from punt_vox.daemon.programs.source_slot import SourceSlot


def _slot(source: IdlePlayback) -> SourceSlot:
    """Return the daemon's channel typed only as the role signals see."""
    return ControlChannel(source)


def test_slot_reads_the_source_it_was_given() -> None:
    first = IdlePlayback()
    assert _slot(first).source is first


def test_retarget_through_the_slot_swaps_the_source() -> None:
    slot = _slot(IdlePlayback())
    second = IdlePlayback()
    slot.retarget(second)
    assert slot.source is second
