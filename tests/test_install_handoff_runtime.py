"""``scripts/install-handoff-runtime.sh`` must run under BSD ``chmod``.

BSD chmod (macOS) reads ``--`` after the mode as a file name, so
``chmod 700 -- dir`` fails there. The test puts a chmod that behaves that way
first on ``PATH`` and runs the script up to its download step.
"""

from __future__ import annotations

import os
import platform
import subprocess
from pathlib import Path

import pytest
from _host_tools import BASH

pytestmark = pytest.mark.subprocess

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts/install-handoff-runtime.sh"

_BSD_CHMOD = """#!/bin/sh
# BSD chmod: the first argument is the mode, and "--" after it is a file.
real=/bin/chmod
[ -x "$real" ] || real=/usr/bin/chmod
if [ "${2-}" = "--" ]; then
  echo "chmod: --: No such file or directory" >&2
  exit 1
fi
exec "$real" "$@"
"""

# Reaching curl proves the directory-creation step passed.
_CURL = '#!/bin/sh\necho reached-curl >> "$VOX_TEST_LOG"\nexit 1\n'


def _supported() -> bool:
    if (platform.system(), platform.machine()) == ("Linux", "x86_64"):
        return True
    if (platform.system(), platform.machine()) == ("Darwin", "arm64"):
        # The installer refuses macOS older than 15 (its Darwin/arm64 branch).
        return int(platform.mac_ver()[0].split(".")[0] or 0) >= 15
    return False


_SUPPORTED = _supported()


def _stub(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


# The script itself refuses other platforms, so there is nothing to run there.
@pytest.mark.skipif(not _SUPPORTED, reason="no handoff runtime for this platform")
def test_store_chmod_is_accepted_by_bsd_chmod(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    # The script's umask 077 would make a fresh store 0700 anyway; an existing
    # looser store is the only way to see the chmod call do anything.
    store = home / ".punt-labs" / "ethos" / "runtimes"
    store.mkdir(parents=True)
    store.chmod(0o755)
    log = tmp_path / "log"
    _stub(bin_dir / "chmod", _BSD_CHMOD)
    _stub(bin_dir / "curl", _CURL)
    env = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "HOME": str(home),
        "VOX_TEST_LOG": str(log),
    }
    proc = subprocess.run(
        [BASH, str(_SCRIPT)],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert "chmod:" not in proc.stderr, proc.stderr
    assert log.exists(), proc.stderr
    assert log.read_text(encoding="utf-8") == "reached-curl\n"
    assert store.stat().st_mode & 0o777 == 0o700
