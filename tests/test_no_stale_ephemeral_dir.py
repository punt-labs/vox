"""No shipped source or the architecture doc names the retired ephemeral dir."""

from __future__ import annotations

from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_STALE = ".punt-labs/vox/ephemeral"


def _candidates() -> list[Path]:
    return [*sorted((_ROOT / "src").rglob("*.py")), _ROOT / "docs/architecture.tex"]


def test_nothing_names_the_retired_ephemeral_directory() -> None:
    named = [
        str(p.relative_to(_ROOT))
        for p in _candidates()
        if _STALE in p.read_text(encoding="utf-8")
    ]
    assert named == []


def test_architecture_doc_does_not_claim_unmute_writes_to_dot_vox() -> None:
    text = (_ROOT / "docs/architecture.tex").read_text(encoding="utf-8")
    assert "Ephemeral output to \\texttt{.vox/}" not in text
