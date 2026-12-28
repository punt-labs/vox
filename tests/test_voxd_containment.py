"""Tests for punt_vox.daemon.containment -- the shared bare-name validator.

Every daemon-owned store resolves a client-supplied bare name through one
``ContainmentRoot``. These tests pin the structural rejections and the
post-resolve containment check once, in the vocabulary of any label, so the
recording store, the play/fetch refs, and the music-part fetch all inherit the
same guard.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from punt_vox.daemon.containment import ContainmentRoot
from punt_vox.daemon.programs.part_location import PartLocation

# Hostile names no store may ever turn into a path outside its root.
_HOSTILE = [
    "/etc/passwd",
    "../../../etc/cron.d/x",
    "sub/dir/out.mp3",
    "a\\b.mp3",
    "..",
    ".",
    "",
    "bad\x00name.mp3",
    "bad\nname.mp3",
    "tab\tname.mp3",
    "esc\x1bname.mp3",
]


@pytest.fixture
def root(tmp_path: Path) -> ContainmentRoot:
    """A containment root labelled ``part name`` over an isolated directory."""
    return ContainmentRoot(tmp_path / "album", "part name")


class TestStructuralRejections:
    """A hostile bare name is refused before any filesystem touch."""

    def test_absolute_rejected(self, root: ContainmentRoot) -> None:
        with pytest.raises(ValueError, match="absolute"):
            root.resolve("/etc/passwd")

    def test_separator_rejected(self, root: ContainmentRoot) -> None:
        with pytest.raises(ValueError, match="separator"):
            root.resolve("a/b.mp3")
        with pytest.raises(ValueError, match="separator"):
            root.resolve("a\\b.mp3")

    def test_dir_tokens_rejected(self, root: ContainmentRoot) -> None:
        with pytest.raises(ValueError, match="filename"):
            root.resolve("..")
        with pytest.raises(ValueError, match="filename"):
            root.resolve(".")

    def test_empty_rejected(self, root: ContainmentRoot) -> None:
        with pytest.raises(ValueError, match="empty"):
            root.resolve("")

    def test_nul_rejected(self, root: ContainmentRoot) -> None:
        with pytest.raises(ValueError, match="NUL"):
            root.resolve("bad\x00name.mp3")

    def test_non_printable_rejected(self, root: ContainmentRoot) -> None:
        with pytest.raises(ValueError, match="non-printable"):
            root.resolve("bad\nname.mp3")

    @pytest.mark.parametrize("hostile", _HOSTILE)
    def test_every_hostile_name_rejected(
        self, root: ContainmentRoot, hostile: str
    ) -> None:
        """Property: every hostile name raises; none resolves inside the root."""
        with pytest.raises(ValueError):
            root.resolve(hostile)


class TestLabelAndContainment:
    """The label carries into the message; a safe name resolves under the root."""

    def test_label_prefixes_the_message(self, tmp_path: Path) -> None:
        root = ContainmentRoot(tmp_path, "recording name")
        with pytest.raises(ValueError, match="recording name"):
            root.resolve("/etc/passwd")

    def test_safe_name_resolves_within_root(self, root: ContainmentRoot) -> None:
        resolved = root.resolve("part-01.mp3")
        assert resolved == (root.root / "part-01.mp3").resolve()
        assert resolved.is_relative_to(root.root.resolve())

    def test_symlink_escape_rejected(self, tmp_path: Path) -> None:
        """A symlink whose target escapes the root is caught after resolve()."""
        outside = tmp_path / "outside"
        outside.mkdir()
        album = tmp_path / "album"
        album.mkdir()
        (album / "evil.mp3").symlink_to(outside / "secret.mp3")
        root = ContainmentRoot(album, "part name")
        with pytest.raises(ValueError, match="escapes"):
            root.resolve("evil.mp3")


class TestRegularFileSize:
    """Sizing a child keeps absence distinct from a corrupt entry."""

    def test_sizes_a_regular_file(self, root: ContainmentRoot) -> None:
        root.root.mkdir()
        (root.root / "001.mp3").write_bytes(b"audio")
        assert root.regular_file_size("001.mp3") == 5

    def test_an_absent_file_is_not_found(self, root: ContainmentRoot) -> None:
        root.root.mkdir()
        with pytest.raises(FileNotFoundError):
            root.regular_file_size("001.mp3")

    def test_a_directory_is_refused(self, root: ContainmentRoot) -> None:
        (root.root / "001.mp3").mkdir(parents=True)
        with pytest.raises(ValueError, match="not a regular file"):
            root.regular_file_size("001.mp3")

    @pytest.mark.parametrize("hostile", _HOSTILE)
    def test_a_hostile_name_is_refused_before_any_stat(
        self, root: ContainmentRoot, hostile: str
    ) -> None:
        with pytest.raises(ValueError):
            root.regular_file_size(hostile)

    def test_a_traversal_name_never_reaches_lstat(
        self, root: ContainmentRoot, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # "../outside.mp3" is a path lstat would happily stat, so only the name
        # gate can raise here; a stat that ran first would be recorded.
        (root.root.parent / "outside.mp3").write_bytes(b"secret")
        root.root.mkdir()
        statted: list[Path] = []
        real_lstat = Path.lstat

        def recording_lstat(path: Path) -> object:
            statted.append(path)
            return real_lstat(path)

        monkeypatch.setattr(Path, "lstat", recording_lstat)
        with pytest.raises(ValueError):
            root.regular_file_size("../outside.mp3")
        assert statted == []


class TestPartFile:
    """A part location is opened only as a regular file inside its album."""

    def test_an_album_root_names_part_names(self, tmp_path: Path) -> None:
        root = ContainmentRoot.for_album(tmp_path)
        assert root.root == tmp_path
        with pytest.raises(ValueError, match="part name"):
            root.resolve("../escape")

    def test_a_regular_part_file_is_returned(self, tmp_path: Path) -> None:
        (tmp_path / "001.mp3").write_bytes(b"x")
        found = ContainmentRoot.part_file(PartLocation(tmp_path, "001.mp3"))
        assert found == tmp_path / "001.mp3"

    def test_an_escaping_part_name_is_refused(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match="part name"):
            ContainmentRoot.part_file(PartLocation(tmp_path, "../001.mp3"))

    def test_a_linked_part_is_the_file_it_points_at(self, tmp_path: Path) -> None:
        album = tmp_path / "album"
        album.mkdir()
        (tmp_path / "real.mp3").write_bytes(b"x")
        (album / "link.mp3").symlink_to(tmp_path / "real.mp3")
        found = ContainmentRoot.part_file(PartLocation(album, "link.mp3"))
        assert found == tmp_path / "real.mp3"

    def test_a_link_to_a_folder_or_to_nothing_is_refused(self, tmp_path: Path) -> None:
        (tmp_path / "folder.mp3").symlink_to(tmp_path)
        (tmp_path / "gone.mp3").symlink_to(tmp_path / "nothing")
        for name in ("folder.mp3", "gone.mp3"):
            with pytest.raises(ValueError, match="part name"):
                ContainmentRoot.part_file(PartLocation(tmp_path, name))
