"""Tests for WorkerCheckout, the project, worktree and branch of one worker."""

from __future__ import annotations

from pathlib import Path

from punt_vox.daemon.workers.worker_checkout import WorkerCheckout


def test_fields_keep_their_names_and_order() -> None:
    checkout = WorkerCheckout(Path("/repo"), Path("/repo/.wt/w1"), "vox-worker/w1")

    assert checkout.project == Path("/repo")
    assert checkout.worktree == Path("/repo/.wt/w1")
    assert checkout.branch == "vox-worker/w1"
    project, worktree, branch = checkout
    assert (project, worktree, branch) == (
        Path("/repo"),
        Path("/repo/.wt/w1"),
        "vox-worker/w1",
    )


def test_replacing_a_field_makes_a_new_checkout() -> None:
    checkout = WorkerCheckout(Path("/repo"), Path("/wt"), "b")

    moved = checkout._replace(branch="other")

    assert moved.branch == "other"
    assert checkout.branch == "b"


def test_equal_fields_make_equal_checkouts() -> None:
    first = WorkerCheckout(Path("/repo"), Path("/wt"), "b")
    second = WorkerCheckout(Path("/repo"), Path("/wt"), "b")

    assert first == second
    assert hash(first) == hash(second)
    assert first != WorkerCheckout(Path("/repo"), Path("/wt"), "c")
