"""Nothing shipped or documented describes ephemeral cleanup that no longer exists."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent

# Each pattern names a claim that was true once and is not now: no code writes
# .punt-labs/vox/ephemeral/ or .vox/, and no clean_ephemeral() exists.
_STALE = re.compile(
    r"\.punt-labs/vox/ephemeral"
    r"|clean\\?_ephemeral"
    r"|ephemeral cleanup"
    r"|Ephemeral output to"
    r"|No Intentional Audio Caching"
)


def _candidates() -> list[Path]:
    shell = [
        *sorted((_ROOT / "plugin" / "hooks").rglob("*.sh")),
        *sorted((_ROOT / "scripts").rglob("*.sh")),
        _ROOT / "install.sh",
    ]
    return [
        *sorted((_ROOT / "src").rglob("*.py")),
        *shell,
        _ROOT / "docs/architecture.tex",
    ]


def test_candidates_include_shell_hooks_and_installer() -> None:
    names = {p.name for p in _candidates()}
    assert "install.sh" in names
    assert "install-handoff-runtime.sh" in names
    assert any(p.parent.name == "hooks" for p in _candidates())


@pytest.mark.parametrize("path", _candidates(), ids=lambda p: str(p.relative_to(_ROOT)))
def test_no_stale_ephemeral_claim(path: Path) -> None:
    hit = _STALE.search(path.read_text(encoding="utf-8"))
    assert hit is None, hit and hit.group(0)
