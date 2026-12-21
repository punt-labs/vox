from subprocess import CompletedProcess

import pytest

from punt_vox.daemon.workers.tmux_probe import TmuxProbe


@pytest.mark.parametrize(
    ("stdout", "stderr", "alive"),
    [
        ("0\n", "", True),
        ("1\n", "", False),
        ("", "can't find session: vox-worker", False),
        ("", "no server running on /local/socket", False),
        ("", "error connecting to /local/socket (No such file or directory)", False),
        ("", "error connecting to /local/socket (Permission denied)", None),
        ("", "", None),
    ],
)
def test_tmux_probe_distinguishes_absence_from_unknown(
    stdout: str, stderr: str, alive: bool | None
) -> None:
    result = CompletedProcess([], int(bool(stderr)), stdout, stderr)
    if alive is None:
        with pytest.raises(RuntimeError, match="liveness probe"):
            TmuxProbe(result).pane_alive()
    else:
        assert TmuxProbe(result).pane_alive() is alive
