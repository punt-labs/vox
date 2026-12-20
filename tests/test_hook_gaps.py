"""Durable hook gap tracking."""

from punt_vox.daemon.hook_gaps import HookGaps


def test_restored_gap_can_be_healed_without_replaying_deliveries() -> None:
    original = HookGaps()
    assert original.observe(4)
    saved = original.report()
    assert not HookGaps.received(saved, 2)
    assert HookGaps.received(saved, 4)

    restored = HookGaps()
    restored.restore(saved)
    assert not restored.observe(4)
    assert restored.observe(2)
    assert restored.report()["missing_ranges"] == [(1, 1), (3, 3)]


def test_the_state_moves_when_a_range_opens_closes_or_expires() -> None:
    gaps = HookGaps()
    gaps.observe(1)
    opened = gaps.state()
    gaps.observe(3)
    assert gaps.state() != opened
    before_close = gaps.state()
    gaps.observe(2)
    assert gaps.state() != before_close
    steady = gaps.state()
    gaps.observe(4)
    assert gaps.state() == steady
    for sequence in range(100, 100 + 2 * 130, 2):  # More ranges than are tracked.
        gaps.observe(sequence)
    assert gaps.state()[1] > 0
