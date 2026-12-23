"""Tests for punt_vox.setup.doctor_guide.GuideCheck."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
from _host_tools import GIT
from _installers import INSTALLERS

from punt_vox.setup.doctor_guide_files import GuideFiles
from punt_vox.setup.doctor_result import CheckResult
from punt_vox.setup.enablement_wiring import RepoEnablements
from punt_vox.setup.guide_stamp import GuideStamp


class TestGuideCheck:
    """The staleness check compares the deposited guide's source-hash stamp
    to a fresh hash of the packaged asset. The four verdicts are distinct
    on purpose -- absent stamp must not read as a false pass, and being
    outside a repo (or in a repo with vox not enabled) is not applicable,
    not a failure.
    """

    def _make_repo(self, tmp_path: Path) -> Path:
        (tmp_path / ".git").mkdir()
        (tmp_path / ".punt-labs" / "vox").mkdir(parents=True)
        return tmp_path

    def _packaged(self, tmp_path: Path) -> Path:
        asset = tmp_path / "packaged.md"
        asset.write_text("packaged body\n", encoding="utf-8")
        return asset

    def test_no_repo_is_not_applicable(self, tmp_path: Path) -> None:
        with patch(
            "punt_vox.setup.doctor_guide_files.find_repo_root", return_value=None
        ):
            results = GuideFiles(INSTALLERS).check()
        assert results == []

    def test_repo_without_deposited_guide_is_not_applicable(
        self, tmp_path: Path
    ) -> None:
        repo = self._make_repo(tmp_path)
        with patch(
            "punt_vox.setup.doctor_guide_files.find_repo_root", return_value=repo
        ):
            results = GuideFiles(INSTALLERS).check()
        # Enablement status is reported even when no guide is deposited.
        assert len(results) == 1
        assert results[0].passed is True
        assert "enablement: off" in results[0].message

    def test_agree_passes(self, tmp_path: Path) -> None:
        repo = self._make_repo(tmp_path)
        packaged = self._packaged(tmp_path)
        stamp = GuideStamp(packaged)
        deposited = repo / ".punt-labs" / "vox" / "CLAUDE.md"
        deposited.write_text(stamp.stamped(), encoding="utf-8")

        with (
            patch(
                "punt_vox.setup.doctor_guide_files.find_repo_root", return_value=repo
            ),
            patch.object(GuideStamp, "for_packaged_asset", return_value=stamp),
        ):
            results = GuideFiles(INSTALLERS).check()
        assert len(results) == 2
        assert results[1].passed is True
        assert "up to date" in results[1].message

    def test_dormant_diverge_warns_and_never_fails(self, tmp_path: Path) -> None:
        repo = self._make_repo(tmp_path)
        packaged = self._packaged(tmp_path)
        stamp = GuideStamp(packaged)
        deposited = repo / ".punt-labs" / "vox" / "CLAUDE.md"
        deposited.write_text(stamp.stamped(), encoding="utf-8")
        # Packaged asset drifts after the deposit was stamped.
        packaged.write_text("new packaged body\n", encoding="utf-8")

        with (
            patch(
                "punt_vox.setup.doctor_guide_files.find_repo_root", return_value=repo
            ),
            patch.object(GuideStamp, "for_packaged_asset", return_value=stamp),
        ):
            results = GuideFiles(INSTALLERS).check()
        assert len(results) == 2
        assert results[1].passed is False
        assert results[1].symbol == "⚠"
        assert "out of date" in results[1].message
        assert "vox enable --scope project --refresh" in results[1].message

    def test_absent_stamp_warns_and_does_not_pass(self, tmp_path: Path) -> None:
        repo = self._make_repo(tmp_path)
        packaged = self._packaged(tmp_path)
        stamp = GuideStamp(packaged)
        deposited = repo / ".punt-labs" / "vox" / "CLAUDE.md"
        # A guide deposited before this stamping existed -- no HTML-comment tail.
        deposited.write_text("unstamped body\n", encoding="utf-8")

        with (
            patch(
                "punt_vox.setup.doctor_guide_files.find_repo_root", return_value=repo
            ),
            patch.object(GuideStamp, "for_packaged_asset", return_value=stamp),
        ):
            results = GuideFiles(INSTALLERS).check()
        assert len(results) == 2
        assert results[1].passed is False
        assert results[1].symbol == "⚠"
        assert "unstamped" in results[1].message
        assert "vox enable --scope project --refresh" in results[1].message

    def test_undecodable_deposit_is_named_and_a_refresh_is_advised(
        self, tmp_path: Path
    ) -> None:
        # A deposit whose bytes cannot be decoded (a corrupt or truncated
        # write) is named for what it is rather than crashing the diagnostic;
        # a refresh replaces it without reading it, so the refresh is advised.
        repo = self._make_repo(tmp_path)
        packaged = self._packaged(tmp_path)
        stamp = GuideStamp(packaged)
        deposited = repo / ".punt-labs" / "vox" / "CLAUDE.md"
        deposited.write_bytes(b"\xff\xfe undecodable \x80\x81")

        with (
            patch(
                "punt_vox.setup.doctor_guide_files.find_repo_root", return_value=repo
            ),
            patch.object(GuideStamp, "for_packaged_asset", return_value=stamp),
        ):
            results = GuideFiles(INSTALLERS).check()
        assert len(results) == 2
        assert results[1].symbol == "⚠"
        assert results[1].message.startswith("deposited guide: not valid utf-8")
        assert "vox enable --scope project --refresh" in results[1].message

    def test_missing_asset_is_a_fail_row_not_a_crash(self, tmp_path: Path) -> None:
        # A broken install (asset deleted) must surface as its own fail row; an
        # uncaught FileNotFoundError would abort the whole ``vox doctor`` run.
        repo = self._make_repo(tmp_path)
        packaged = self._packaged(tmp_path)
        stamp = GuideStamp(packaged)
        deposited = repo / ".punt-labs" / "vox" / "CLAUDE.md"
        deposited.write_text(stamp.stamped(), encoding="utf-8")
        packaged.unlink()

        with (
            patch(
                "punt_vox.setup.doctor_guide_files.find_repo_root", return_value=repo
            ),
            patch.object(GuideStamp, "for_packaged_asset", return_value=stamp),
        ):
            results = GuideFiles(INSTALLERS).check()
        assert len(results) == 2
        assert results[1].symbol == "✗"
        assert results[1].message == (
            "deposited guide: packaged asset unreadable "
            "(no such file or directory) — reinstall punt-vox"
        )

    def test_unreadable_asset_is_a_fail_row(self, tmp_path: Path) -> None:
        repo = self._make_repo(tmp_path)
        packaged = self._packaged(tmp_path)
        stamp = GuideStamp(packaged)
        deposited = repo / ".punt-labs" / "vox" / "CLAUDE.md"
        deposited.write_text(stamp.stamped(), encoding="utf-8")

        def raise_permission(*_args: object, **_kwargs: object) -> bytes:
            raise PermissionError(13, "Permission denied", str(packaged))

        with (
            patch(
                "punt_vox.setup.doctor_guide_files.find_repo_root", return_value=repo
            ),
            patch.object(GuideStamp, "for_packaged_asset", return_value=stamp),
            patch.object(Path, "read_bytes", raise_permission),
        ):
            results = GuideFiles(INSTALLERS).check()
        assert len(results) == 2
        assert results[1].symbol == "✗"
        assert "packaged asset unreadable (permission denied)" in results[1].message

    def test_asset_failure_names_no_host_path(self, tmp_path: Path) -> None:
        # Doctor emits verdicts, never host locations: the asset row carries
        # the reason, not the absolute install path inside the exception.
        repo = self._make_repo(tmp_path)
        packaged = self._packaged(tmp_path)
        stamp = GuideStamp(packaged)
        (repo / ".punt-labs" / "vox" / "CLAUDE.md").write_text(
            stamp.stamped(), encoding="utf-8"
        )
        packaged.unlink()

        with (
            patch(
                "punt_vox.setup.doctor_guide_files.find_repo_root", return_value=repo
            ),
            patch.object(GuideStamp, "for_packaged_asset", return_value=stamp),
        ):
            results = GuideFiles(INSTALLERS).check()
        assert str(packaged) not in results[1].message

    def test_missing_asset_wins_over_an_unstamped_deposit(self, tmp_path: Path) -> None:
        # A missing packaged asset is an installation fault: advising vox enable would
        # fail on the same missing asset.
        repo = self._make_repo(tmp_path)
        packaged = self._packaged(tmp_path)
        stamp = GuideStamp(packaged)
        deposited = repo / ".punt-labs" / "vox" / "CLAUDE.md"
        deposited.write_text("unstamped body\n", encoding="utf-8")
        packaged.unlink()

        with (
            patch(
                "punt_vox.setup.doctor_guide_files.find_repo_root", return_value=repo
            ),
            patch.object(GuideStamp, "for_packaged_asset", return_value=stamp),
        ):
            results = GuideFiles(INSTALLERS).check()
        assert len(results) == 2
        assert results[1].symbol == "✗"
        assert "packaged asset unreadable" in results[1].message
        assert "unstamped" not in results[1].message


class TestImportLineCheck:
    """An enabled repo loads the guide only through its ``@``-import line, so
    doctor must say when the marker and guide exist but the line does not.
    """

    _SHARED_LINE = "@.punt-labs/vox/CLAUDE.md"
    _LOCAL_LINE = "@.punt-labs/local/vox/CLAUDE.md"

    def _enable(self, repo: Path, scope: str, *, guide: bool = True) -> Path:
        """Write the marker (and a current guide) for *scope*; return the guide path."""
        self._git(repo)
        vox_dir = repo / ".punt-labs" / ("vox" if scope == "project" else "local/vox")
        vox_dir.mkdir(parents=True)
        (vox_dir / "enabled").write_text("", encoding="utf-8")
        deposited = vox_dir / "CLAUDE.md"
        if guide:
            deposited.write_text(self._stamp(repo).stamped(), encoding="utf-8")
        return deposited

    @staticmethod
    def _git(repo: Path) -> None:
        """Make *repo* a real git repository that ignores the personal paths.

        A refresh of the personal scope asks git whether each path it writes is
        ignored and untracked, so the diagnostic does too.
        """
        if (repo / ".git").exists():
            return
        subprocess.run([GIT, "init", "-q", str(repo)], check=True)
        exclude = repo / ".git" / "info" / "exclude"
        exclude.parent.mkdir(exist_ok=True)
        exclude.write_text(
            ".punt-labs/local/\nCLAUDE.local.md\n.claude/settings.local.json\n",
            encoding="utf-8",
        )

    def _stamp(self, repo: Path) -> GuideStamp:
        asset = repo / "packaged.md"
        asset.write_text("packaged body\n", encoding="utf-8")
        return GuideStamp(asset)

    def _run(self, repo: Path) -> list[CheckResult]:
        return self._run_with(repo, self._stamp(repo))

    @staticmethod
    def _run_with(repo: Path, stamp: GuideStamp) -> list[CheckResult]:
        with (
            patch(
                "punt_vox.setup.doctor_guide_files.find_repo_root", return_value=repo
            ),
            patch.object(GuideStamp, "for_packaged_asset", return_value=stamp),
        ):
            return GuideFiles(INSTALLERS).check()

    @pytest.mark.parametrize(
        ("scope", "host", "line", "command"),
        [
            (
                "project",
                "CLAUDE.md",
                _SHARED_LINE,
                "run 'vox enable --scope project --refresh' to refresh",
            ),
            (
                "local",
                "CLAUDE.local.md",
                _LOCAL_LINE,
                "run 'vox enable --refresh' to refresh",
            ),
        ],
    )
    def test_missing_import_line_fails_and_names_the_scoped_repair(
        self, tmp_path: Path, scope: str, host: str, line: str, command: str
    ) -> None:
        self._enable(tmp_path, scope)
        row = self._run(tmp_path)[-1]
        assert row.symbol == "✗"
        assert f"{host} lacks {line}" in row.message
        assert command in row.message

    @pytest.mark.parametrize(
        ("scope", "host", "line"),
        [
            ("project", "CLAUDE.md", _SHARED_LINE),
            ("local", "CLAUDE.local.md", _LOCAL_LINE),
        ],
    )
    def test_present_import_line_passes(
        self, tmp_path: Path, scope: str, host: str, line: str
    ) -> None:
        self._enable(tmp_path, scope)
        (tmp_path / host).write_text(f"# Notes\n\n{line}\n", encoding="utf-8")
        results = self._run(tmp_path)
        assert all(r.passed for r in results)
        assert "import line: present" in results[-1].message

    def test_import_line_inside_code_fence_does_not_count(self, tmp_path: Path) -> None:
        self._enable(tmp_path, "project")
        (tmp_path / "CLAUDE.md").write_text(
            f"```\n{self._SHARED_LINE}\n```\n", encoding="utf-8"
        )
        assert self._run(tmp_path)[-1].symbol == "✗"

    def test_missing_guide_fails_and_names_the_scoped_repair(
        self, tmp_path: Path
    ) -> None:
        self._enable(tmp_path, "project", guide=False)
        (tmp_path / "CLAUDE.md").write_text(f"{self._SHARED_LINE}\n", encoding="utf-8")
        row = self._run(tmp_path)[1]
        assert row.symbol == "✗"
        assert "deposited guide: missing" in row.message
        assert "run 'vox enable --scope project --refresh' to refresh" in row.message

    def test_project_scope_ignores_a_guide_in_the_local_directory(
        self, tmp_path: Path
    ) -> None:
        # The shared guide is what loads under the shared marker; a current
        # personal guide beside it must not read as a healthy deposit.
        self._enable(tmp_path, "project", guide=False)
        local = tmp_path / ".punt-labs" / "local" / "vox"
        local.mkdir(parents=True)
        (local / "CLAUDE.md").write_text(self._stamp(tmp_path).stamped(), "utf-8")
        (tmp_path / "CLAUDE.md").write_text(f"{self._SHARED_LINE}\n", encoding="utf-8")
        messages = [r.message for r in self._run(tmp_path)]
        assert any("deposited guide: missing" in m for m in messages)
        assert not any("up to date" in m for m in messages)

    def test_disabled_repo_reports_no_import_row(self, tmp_path: Path) -> None:
        (tmp_path / ".git").mkdir()
        (tmp_path / ".punt-labs" / "vox").mkdir(parents=True)
        assert not any("import line" in r.message for r in self._run(tmp_path))

    def test_personal_disable_over_project_enable_still_checks_shared_files(
        self, tmp_path: Path
    ) -> None:
        # The shared guide keeps loading under a personal ``disabled`` marker.
        self._enable(tmp_path, "project", guide=False)
        local = tmp_path / ".punt-labs" / "local" / "vox"
        local.mkdir(parents=True)
        (local / "disabled").write_text("", encoding="utf-8")
        messages = [r.message for r in self._run(tmp_path)]
        assert any("deposited guide: missing" in m for m in messages)
        assert any("import line: CLAUDE.md lacks" in m for m in messages)

    def test_project_remedy_is_accepted_by_the_command_it_names(
        self, tmp_path: Path
    ) -> None:
        self._enable(tmp_path, "project")
        assert self._run(tmp_path)[-1].symbol == "✗"
        RepoEnablements(tmp_path, INSTALLERS).scoped("project").enable(refresh=True)
        with patch(
            "punt_vox.setup.doctor_guide_files.find_repo_root", return_value=tmp_path
        ):
            rows = GuideFiles(INSTALLERS).check()
        assert all(r.passed for r in rows), [r.message for r in rows]

    def test_local_remedy_is_accepted_by_the_command_it_names(
        self, tmp_path: Path
    ) -> None:
        subprocess.run([GIT, "init", "-q", str(tmp_path)], check=True)
        self._enable(tmp_path, "local")
        assert self._run(tmp_path)[-1].symbol == "✗"
        RepoEnablements(tmp_path, INSTALLERS).scoped("local").enable(refresh=True)
        with patch(
            "punt_vox.setup.doctor_guide_files.find_repo_root", return_value=tmp_path
        ):
            rows = GuideFiles(INSTALLERS).check()
        assert all(r.passed for r in rows), [r.message for r in rows]

    @pytest.mark.skipif(os.geteuid() == 0, reason="root reads every directory")
    def test_unreadable_marker_warns_instead_of_reading_as_off(
        self, tmp_path: Path
    ) -> None:
        self._enable(tmp_path, "project")
        shared = tmp_path / ".punt-labs" / "vox"
        shared.chmod(0o000)
        try:
            messages = [r.message for r in self._run(tmp_path)]
        finally:
            shared.chmod(0o700)
        assert "enablement marker unreadable (permission denied)" in messages

    @pytest.mark.skipif(os.geteuid() == 0, reason="root reads every file")
    def test_unreadable_deposit_reports_the_cause_not_a_refresh(
        self, tmp_path: Path
    ) -> None:
        guide = self._enable(tmp_path, "project")
        (tmp_path / "CLAUDE.md").write_text(f"{self._SHARED_LINE}\n", encoding="utf-8")
        guide.chmod(0o000)
        try:
            row = self._run(tmp_path)[1]
        finally:
            guide.chmod(0o600)
        assert row.message == "deposited guide: unreadable (permission denied)"

    def test_undecodable_enabled_deposit_keeps_the_refresh_hint(
        self, tmp_path: Path
    ) -> None:
        guide = self._enable(tmp_path, "project")
        (tmp_path / "CLAUDE.md").write_text(f"{self._SHARED_LINE}\n", encoding="utf-8")
        guide.write_bytes(b"\xff\xfe undecodable \x80\x81")
        row = self._run(tmp_path)[1]
        assert row.message.startswith("deposited guide: not valid utf-8")
        assert "vox enable --scope project --refresh" in row.message

    def test_asset_failure_rows_name_their_scope_when_two_guides_are_found(
        self, tmp_path: Path
    ) -> None:
        # No scope is enabled; both deposits are still checked and told apart.
        (tmp_path / ".git").mkdir()
        stamp = self._stamp(tmp_path)
        for parts in (("vox",), ("local", "vox")):
            vox_dir = tmp_path.joinpath(".punt-labs", *parts)
            vox_dir.mkdir(parents=True)
            (vox_dir / "CLAUDE.md").write_text(stamp.stamped(), encoding="utf-8")
        (tmp_path / "packaged.md").unlink()
        messages = [r.message for r in self._run_with(tmp_path, stamp)]
        for scope in ("project", "local"):
            prefix = f"deposited guide ({scope}): packaged asset unreadable"
            assert any(m.startswith(prefix) for m in messages)

    @pytest.mark.parametrize("target", ["outside", "deposit"])
    def test_a_host_link_a_refresh_would_refuse_is_reported_not_advised(
        self, tmp_path: Path, target: str
    ) -> None:
        guide = self._enable(tmp_path, "project")
        outside = tmp_path.parent / f"{tmp_path.name}-outside.md"
        outside.write_text("# elsewhere\n", encoding="utf-8")
        (tmp_path / "CLAUDE.md").symlink_to(outside if target == "outside" else guide)
        row = self._run(tmp_path)[-1]
        assert row.symbol == "⚠"
        assert "CLAUDE.md" in row.message
        assert "--refresh" not in row.message
        assert str(tmp_path) not in row.message

    def test_host_is_read_only_by_the_audit_and_the_preflight(
        self, tmp_path: Path
    ) -> None:
        self._enable(tmp_path, "project")
        host = tmp_path / "CLAUDE.md"
        host.write_text("# rules\n", encoding="utf-8")
        real = Path.read_text
        reads: list[Path] = []

        def counting(path: Path, *args: object, **kwargs: object) -> str:
            if path == host:
                reads.append(path)
            return real(path, *args, **kwargs)  # type: ignore[arg-type]

        with patch.object(Path, "read_text", counting):
            self._run(tmp_path)
        assert len(reads) == 2

    def test_duplicate_import_line_warns_and_names_the_duplicate(
        self, tmp_path: Path
    ) -> None:
        self._enable(tmp_path, "project")
        (tmp_path / "CLAUDE.md").write_text(
            f"{self._SHARED_LINE}\n\n{self._SHARED_LINE}\n", encoding="utf-8"
        )
        row = self._run(tmp_path)[-1]
        assert row.symbol == "⚠"
        assert f"carries {self._SHARED_LINE} 2 times" in row.message
        assert "remove all but one copy" in row.message
        assert "--refresh" not in row.message

    @pytest.mark.skipif(os.geteuid() == 0, reason="root reads every file")
    def test_unreadable_host_names_the_cause_not_a_refresh(
        self, tmp_path: Path
    ) -> None:
        self._enable(tmp_path, "project")

        host = tmp_path / "CLAUDE.md"
        host.write_text("# rules\n", encoding="utf-8")
        host.chmod(0o000)
        try:
            row = self._run(tmp_path)[-1]
        finally:
            host.chmod(0o600)
        assert row.symbol == "⚠"
        assert "PermissionError: permission denied" in row.message
        assert "fix the file's permissions or encoding" in row.message
        assert "--refresh" not in row.message

    def test_host_that_is_a_directory_is_not_advised_a_refresh(
        self, tmp_path: Path
    ) -> None:
        self._enable(tmp_path, "project")
        (tmp_path / "CLAUDE.md").mkdir()
        row = self._run(tmp_path)[-1]
        assert "CLAUDE.md is not a regular file" in row.message
        assert "--refresh" not in row.message

    def test_non_utf8_host_names_the_encoding_not_a_refresh(
        self, tmp_path: Path
    ) -> None:
        self._enable(tmp_path, "project")
        (tmp_path / "CLAUDE.md").write_bytes(b"\xff\xfe not utf-8 \x80")
        row = self._run(tmp_path)[-1]
        assert "UnicodeDecodeError" in row.message
        assert "fix the file's permissions or encoding" in row.message
        assert "--refresh" not in row.message

    def test_dangling_host_link_a_refresh_can_create_is_advised_one(
        self, tmp_path: Path
    ) -> None:
        self._enable(tmp_path, "project")
        (tmp_path / "CLAUDE.md").symlink_to("AGENTS.md")
        row = self._run(tmp_path)[-1]
        assert row.symbol == "✗"
        assert "vox enable --scope project --refresh" in row.message
        RepoEnablements(tmp_path, INSTALLERS).scoped("project").enable(refresh=True)
        with patch(
            "punt_vox.setup.doctor_guide_files.find_repo_root", return_value=tmp_path
        ):
            rows = GuideFiles(INSTALLERS).check()
        assert all(r.passed for r in rows), [r.message for r in rows]

    def test_dangling_host_link_leaving_the_repo_is_reported_not_advised(
        self, tmp_path: Path
    ) -> None:
        self._enable(tmp_path, "project")
        (tmp_path / "CLAUDE.md").symlink_to(tmp_path.parent / "nowhere-else.md")
        row = self._run(tmp_path)[-1]
        assert row.symbol == "⚠"
        assert "--refresh" not in row.message
        assert str(tmp_path) not in row.message

    def test_host_ending_in_an_unclosed_fence_reports_the_refusal(
        self, tmp_path: Path
    ) -> None:
        self._enable(tmp_path, "project")
        (tmp_path / "CLAUDE.md").write_text("```\nnever closed\n", encoding="utf-8")
        row = self._run(tmp_path)[-1]
        assert row.symbol == "⚠"
        assert "CLAUDE.md ends inside an unclosed code fence" in row.message
        assert str(tmp_path) not in row.message
        assert "--refresh" not in row.message

    @pytest.mark.parametrize("blocker", ["directory", "dangling_link"])
    def test_a_blocked_guide_path_names_what_to_remove_not_a_refresh(
        self, tmp_path: Path, blocker: str
    ) -> None:
        guide = self._enable(tmp_path, "project", guide=False)
        (tmp_path / "CLAUDE.md").write_text(f"{self._SHARED_LINE}\n", encoding="utf-8")
        if blocker == "directory":
            guide.mkdir()
        else:
            guide.symlink_to("nowhere.md")
        row = self._run(tmp_path)[1]
        assert row.symbol == "✗"
        assert "CLAUDE.md" in row.message
        assert "move or remove" in row.message
        assert "--refresh" not in row.message
        assert str(tmp_path) not in row.message

    @pytest.mark.skipif(os.geteuid() == 0, reason="root reads every directory")
    def test_permission_errors_show_even_when_is_file_swallows_them(
        self, tmp_path: Path
    ) -> None:
        # Python 3.14 Path.is_file answers False for a directory it cannot
        # search; doctor must not read that as an absent marker.
        self._enable(tmp_path, "project")
        shared = tmp_path / ".punt-labs" / "vox"
        shared.chmod(0o000)
        try:
            with patch.object(Path, "is_file", autospec=True, return_value=False):
                messages = [r.message for r in self._run(tmp_path)]
        finally:
            shared.chmod(0o700)
        assert "enablement marker unreadable (permission denied)" in messages
        assert "deposited guide: unreadable (permission denied)" in messages

    def test_a_refusal_row_names_no_path_even_when_the_path_has_an_apostrophe(
        self, tmp_path: Path
    ) -> None:
        # repr double-quotes a path holding an apostrophe, so no pattern
        # over quotes can find it: the row is built without the refusal text.
        self._enable(tmp_path, "project")
        outside = tmp_path.parent / f"{tmp_path.name}-it's.md"
        outside.write_text("# elsewhere\n", encoding="utf-8")
        (tmp_path / "CLAUDE.md").symlink_to(outside)
        row = self._run(tmp_path)[-1]
        assert row.symbol == "⚠"
        assert str(tmp_path.parent) not in row.message
        assert "it's" not in row.message

    def test_a_personal_scope_still_enabled_under_project_is_checked_by_hand(
        self, tmp_path: Path
    ) -> None:
        # Punt Kit audits each scope against its own marker, so a personal
        # import missing under an enabled project scope is reported. No command
        # repairs it (a personal refresh is refused while the shared marker is
        # on), so the row is a warning naming the manual step.
        self._enable(tmp_path, "project")
        self._enable(tmp_path, "local")
        (tmp_path / "CLAUDE.md").write_text(f"{self._SHARED_LINE}\n", encoding="utf-8")
        rows = self._run(tmp_path)
        local = [r for r in rows if "(local)" in r.message]
        assert any("CLAUDE.local.md lacks" in r.message for r in local)
        assert all(r.symbol != "✗" for r in local)
        assert all(
            ".punt-labs/local/vox/enabled" in r.message
            for r in local
            if r.symbol != "✓"
        )
        assert not any("vox disable" in r.message for r in rows)
        assert not any(r.symbol == "✗" for r in rows)
        with pytest.raises(ValueError, match="managed in project scope"):
            RepoEnablements(tmp_path, INSTALLERS).scoped("local").enable(refresh=True)

    def test_a_dormant_stale_personal_copy_never_fails(self, tmp_path: Path) -> None:
        (tmp_path / ".git").mkdir()
        stamp = self._stamp(tmp_path)
        shared = tmp_path / ".punt-labs" / "vox"
        local = tmp_path / ".punt-labs" / "local" / "vox"
        for directory in (shared, local):
            directory.mkdir(parents=True)
        (shared / "CLAUDE.md").write_text(stamp.stamped(), encoding="utf-8")
        old = tmp_path / "old.md"
        old.write_text("an older packaged body\n", encoding="utf-8")
        (local / "CLAUDE.md").write_text(GuideStamp(old).stamped(), encoding="utf-8")
        rows = self._run_with(tmp_path, stamp)
        assert not any(r.symbol == "✗" for r in rows)

    def test_a_latin1_host_is_unreadable_and_a_refresh_refuses_it_too(
        self, tmp_path: Path
    ) -> None:
        # Not repaired by decoding leniently: the refresh reads strictly, so
        # doctor does too, and advises no refresh that would stop.
        self._enable(tmp_path, "project")
        (tmp_path / "CLAUDE.md").write_bytes(
            f"caf\xe9\n{self._SHARED_LINE}\n".encode("latin-1")
        )
        row = self._run(tmp_path)[-1]
        assert "UnicodeDecodeError" in row.message
        assert "--refresh" not in row.message
        with pytest.raises(UnicodeDecodeError):
            RepoEnablements(tmp_path, INSTALLERS).scoped("project").enable(refresh=True)

    @pytest.mark.skipif(os.geteuid() == 0, reason="root searches every directory")
    def test_an_unsearchable_settings_directory_is_reported_not_raised(
        self, tmp_path: Path
    ) -> None:
        self._enable(tmp_path, "project")
        (tmp_path / "CLAUDE.md").write_text("# rules\n", encoding="utf-8")
        claude_dir = tmp_path / ".claude"
        claude_dir.mkdir()
        claude_dir.chmod(0o000)
        try:
            row = self._run(tmp_path)[-1]
        finally:
            claude_dir.chmod(0o700)
        # Containment of the host could not be shown, so it is a warning.
        assert row.symbol == "⚠"
        assert "permission denied" in row.message
        assert "--refresh" not in row.message

    def test_a_symlinked_disable_marker_does_not_hide_the_personal_scope(
        self, tmp_path: Path
    ) -> None:
        self._enable(tmp_path, "local")
        local = tmp_path / ".punt-labs" / "local" / "vox"
        real = tmp_path / "real-marker"
        real.write_text("", encoding="utf-8")
        (local / "disabled").symlink_to(real)
        rows = self._run(tmp_path)
        assert any("CLAUDE.local.md lacks" in r.message for r in rows)

    def test_a_symlinked_enable_marker_does_not_enable_the_personal_scope(
        self, tmp_path: Path
    ) -> None:
        self._enable(tmp_path, "local")
        marker = tmp_path / ".punt-labs" / "local" / "vox" / "enabled"
        real = tmp_path / "real-marker"
        real.write_text("", encoding="utf-8")
        marker.unlink()
        marker.symlink_to(real)
        rows = self._run(tmp_path)
        assert not any(r.message.startswith("import line") for r in rows)

    def test_a_missing_line_is_not_advised_a_refresh_the_guide_blocks(
        self, tmp_path: Path
    ) -> None:
        guide = self._enable(tmp_path, "project", guide=False)
        guide.mkdir()
        rows = self._run(tmp_path)
        assert all("--refresh" not in r.message for r in rows)
        assert any("move or remove" in r.message for r in rows)

    def test_a_missing_guide_is_not_advised_a_refresh_the_host_blocks(
        self, tmp_path: Path
    ) -> None:
        self._enable(tmp_path, "project", guide=False)
        (tmp_path / "CLAUDE.md").write_bytes(b"\xff\xfe not utf-8\n")
        rows = self._run(tmp_path)
        guide_row = next(r for r in rows if r.message.startswith("deposited guide"))
        assert guide_row.symbol == "✗"
        assert "--refresh" not in guide_row.message
        assert "cannot be read" in guide_row.message

    def test_a_guide_the_inventory_does_not_list_is_not_owned(
        self, tmp_path: Path
    ) -> None:
        guide = self._enable(tmp_path, "project")
        (tmp_path / "CLAUDE.md").write_text(f"{self._SHARED_LINE}\n", encoding="utf-8")
        (guide.parent / ".vendored-manifest").write_text(
            ".vendored-manifest\n", encoding="utf-8"
        )
        asset = tmp_path / "packaged.md"
        asset.write_text("a newer packaged body\n", encoding="utf-8")
        rows = self._run_with(tmp_path, GuideStamp(asset))
        guide_row = next(r for r in rows if r.message.startswith("deposited guide"))
        assert "out of date" in guide_row.message
        assert "not owned by vox; move or remove it" in guide_row.message
        assert "--refresh" not in guide_row.message

    def test_a_symlinked_guide_is_not_advised_a_refresh(self, tmp_path: Path) -> None:
        guide = self._enable(tmp_path, "project")
        (tmp_path / "CLAUDE.md").write_text(f"{self._SHARED_LINE}\n", encoding="utf-8")
        real = tmp_path / "real-guide.md"
        real.write_text(guide.read_text(encoding="utf-8"), encoding="utf-8")
        asset = tmp_path / "packaged.md"
        asset.write_text("a newer packaged body\n", encoding="utf-8")
        guide.unlink()
        guide.symlink_to(real)
        rows = self._run_with(tmp_path, GuideStamp(asset))
        guide_row = next(r for r in rows if r.message.startswith("deposited guide"))
        assert "out of date" in guide_row.message
        assert "move or remove it" in guide_row.message
        assert "--refresh" not in guide_row.message

    def test_an_opted_out_checkout_is_not_advised_a_refresh(
        self, tmp_path: Path
    ) -> None:
        guide = self._enable(tmp_path, "project")
        (guide.parent / "opt-out").write_text("", encoding="utf-8")
        asset = tmp_path / "packaged.md"
        asset.write_text("a newer packaged body\n", encoding="utf-8")
        rows = self._run_with(tmp_path, GuideStamp(asset))
        guide_row = next(r for r in rows if r.message.startswith("deposited guide"))
        assert "out of date" in guide_row.message
        assert "opted out" in guide_row.message
        assert "--refresh" not in guide_row.message

    def test_a_broken_install_is_named_before_a_missing_guide(
        self, tmp_path: Path
    ) -> None:
        self._enable(tmp_path, "project", guide=False)
        (tmp_path / "CLAUDE.md").write_text(f"{self._SHARED_LINE}\n", encoding="utf-8")
        gone = GuideStamp(tmp_path / "no-such-asset.md")
        rows = self._run_with(tmp_path, gone)
        guide_row = next(r for r in rows if r.message.startswith("deposited guide"))
        assert guide_row.symbol == "✗"
        assert "reinstall punt-vox" in guide_row.message
        assert "--refresh" not in guide_row.message

    def test_a_personal_host_linked_outside_is_never_read_by_doctor(
        self, tmp_path: Path
    ) -> None:
        # Both scopes are on, so the personal preflight would stop at the shared
        # marker; the containment check must still come first.
        self._enable(tmp_path, "project")
        self._enable(tmp_path, "local")
        (tmp_path / "CLAUDE.md").write_text(f"{self._SHARED_LINE}\n", encoding="utf-8")
        outside = tmp_path.parent / f"{tmp_path.name}-outside.md"
        outside.write_text(f"{self._LOCAL_LINE}\n", encoding="utf-8")
        (tmp_path / "CLAUDE.local.md").symlink_to(outside)
        real = Path.read_text
        touched: list[Path] = []

        def spying(path: Path, *args: object, **kwargs: object) -> str:
            if path.resolve() == outside.resolve():
                touched.append(path)
            return real(path, *args, **kwargs)  # type: ignore[arg-type]

        with patch.object(Path, "read_text", spying):
            rows = self._run(tmp_path)
        assert touched == []
        assert not any(
            "present in" in r.message for r in rows if "(local)" in r.message
        )
        assert str(outside) not in " ".join(r.message for r in rows)

    def test_every_row_says_reinstall_when_the_packaged_asset_is_missing(
        self, tmp_path: Path
    ) -> None:
        guide = self._enable(tmp_path, "project")
        (guide.parent / ".vendored-manifest").write_text(
            ".vendored-manifest\nCLAUDE.md\n", encoding="utf-8"
        )
        stamp = self._stamp(tmp_path)
        (tmp_path / "packaged.md").unlink()
        rows = self._run_with(tmp_path, stamp)
        assert all("--refresh" not in r.message for r in rows)
        assert all(
            "reinstall punt-vox" in r.message
            for r in rows
            if r.message.startswith(("deposited guide", "import line"))
        )

    def test_a_packaged_asset_that_is_not_utf8_is_a_broken_install_on_every_row(
        self, tmp_path: Path
    ) -> None:
        self._enable(tmp_path, "project")
        stamp = self._stamp(tmp_path)
        (tmp_path / "packaged.md").write_bytes(b"\xff\xfe")
        rows = self._run_with(tmp_path, stamp)
        assert all("--refresh" not in r.message for r in rows)
        guide_row = next(r for r in rows if r.message.startswith("deposited guide"))
        assert guide_row.symbol == "✗"
        assert "not valid utf-8" in guide_row.message
        assert "reinstall punt-vox" in guide_row.message
        import_row = next(r for r in rows if r.message.startswith("import line"))
        assert "reinstall punt-vox" in import_row.message
