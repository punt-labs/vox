"""``scripts/install-handoff-runtime.sh`` must run under BSD ``chmod``.

BSD chmod (macOS) reads ``--`` after the mode as a file name, so
``chmod 700 -- dir`` fails there. The test puts a chmod that behaves that way
first on ``PATH`` and runs the script up to its download step.
"""

from __future__ import annotations

import platform
import subprocess
from pathlib import Path

import pytest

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

_SUPPORTED = (platform.system(), platform.machine()) in {
    ("Linux", "x86_64"),
    ("Darwin", "arm64"),
}


def _stub(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


@pytest.mark.skipif(not _SUPPORTED, reason="no handoff runtime for this platform")
def test_store_chmod_is_accepted_by_bsd_chmod(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    log = tmp_path / "log"
    _stub(bin_dir / "chmod", _BSD_CHMOD)
    _stub(bin_dir / "curl", _CURL)
    env = {
        "PATH": f"{bin_dir}:/usr/local/bin:/usr/bin:/bin",
        "HOME": str(home),
        "VOX_TEST_LOG": str(log),
    }
    proc = subprocess.run(
        ["bash", str(_SCRIPT)],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert "chmod:" not in proc.stderr, proc.stderr
    assert log.read_text(encoding="utf-8") == "reached-curl\n", proc.stderr
