"""UnsavedWork says what a retire would discard, and names it."""

from __future__ import annotations

import pytest

from punt_vox.daemon.workers.unsaved_work import UnsavedWork


def test_nothing_unsaved_is_merged_and_absent() -> None:
    clean = UnsavedWork(0, False, "main")
    assert clean.merged
    assert not clean.present


@pytest.mark.parametrize(
    "work",
    [
        UnsavedWork(2, False, "main"),
        UnsavedWork(0, True, "main"),
        UnsavedWork(0, False, "main", (".tmp/",)),
    ],
)
def test_each_kind_of_unsaved_work_is_present(work: UnsavedWork) -> None:
    assert work.present


def test_only_commits_make_a_branch_unmerged() -> None:
    assert not UnsavedWork(1, False, "main").merged
    assert UnsavedWork(0, True, "main", (".env",)).merged


def test_found_names_every_kind_and_the_default_branch() -> None:
    work = UnsavedWork(2, True, "origin/main", (".tmp/", ".env"))
    assert work.found() == (
        "2 commits not in origin/main and uncommitted changes in its worktree "
        "and git-ignored files in its worktree (.tmp/, .env)"
    )


def test_found_says_commit_in_the_singular() -> None:
    assert UnsavedWork(1, False, "main").found() == "1 commit not in main"


def test_found_names_five_ignored_files_and_counts_the_rest() -> None:
    names = tuple(f"f{n}" for n in range(8))
    assert (
        UnsavedWork(0, False, "main", names)
        .found()
        .endswith("(f0, f1, f2, f3, f4 and 3 more)")
    )
