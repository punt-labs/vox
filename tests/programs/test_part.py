"""Tests for Part, PartStatus, and the FrozenParts failed-Part map."""

from __future__ import annotations

import pytest

from punt_vox.daemon.programs import Part, PartStatus


class TestPart:
    def test_valid(self) -> None:
        part = Part("abc", 3)
        assert part.identity == "abc"
        assert part.index == 3

    def test_empty_identity_rejected(self) -> None:
        with pytest.raises(ValueError, match="identity"):
            Part("", 1)

    def test_index_below_one_rejected(self) -> None:
        with pytest.raises(ValueError, match=">= 1"):
            Part("abc", 0)

    def test_identity_is_equality(self) -> None:
        # Same audio identity, different index metadata -> same Part.
        assert Part("abc", 1) == Part("abc", 9)
        assert Part("abc", 1) != Part("xyz", 1)

    def test_hash_follows_identity(self) -> None:
        assert hash(Part("abc", 1)) == hash(Part("abc", 5))

    def test_dedups_in_a_set(self) -> None:
        assert len({Part("abc", 1), Part("abc", 2)}) == 1

    def test_not_equal_to_foreign_type(self) -> None:
        assert Part("abc", 1) != "abc"

    def test_repr(self) -> None:
        assert repr(Part("abc", 2)) == "Part(identity='abc', index=2)"


def test_part_status_values() -> None:
    assert PartStatus.READY.value == "ready"
    assert {s.value for s in PartStatus} == {
        "pending",
        "generating",
        "ready",
        "failed",
    }
