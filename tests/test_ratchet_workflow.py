"""Lock the ratchet wiring: the make targets, the CI steps and the goal tables."""

from __future__ import annotations

import tomllib
from fnmatch import fnmatchcase
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/lint.yml"
MAKEFILE = ROOT / "Makefile"
GATES = (
    "check-oo",
    "check-coupling",
    "check-suppressions",
    "check-layers",
    "check-design",
    "check-goal",
)


def make_check_line() -> str:
    return next(
        line for line in MAKEFILE.read_text().splitlines() if line.startswith("check:")
    )


def workflow_step(name: str) -> str:
    """Return one workflow step's text, without YAML comments or later steps."""
    source = "\n".join(
        line
        for line in WORKFLOW.read_text().splitlines()
        if not line.lstrip().startswith("#")
    )
    return source.split(f"      - name: {name}\n", 1)[1].split("\n      - ", 1)[0]


def test_full_report_includes_non_gating_design_scan() -> None:
    report = MAKEFILE.read_text().split("\nreport:", 1)[1].split("\nformat:", 1)[0]
    assert "\t-uv run oo-ratchet design list src/punt_vox/\n" in report


def test_make_check_runs_every_ratchet_gate() -> None:
    check = make_check_line()
    for gate in GATES:
        assert gate in check.split()


def test_design_gate_blocks_by_default() -> None:
    text = MAKEFILE.read_text()
    assert "DESIGN_VERB ?= check" in text
    assert "design-shadow" not in text
    assert "design-shadow" not in WORKFLOW.read_text()


def test_pull_request_step_compares_every_gate_with_the_merge_base() -> None:
    step = workflow_step("OO ratchet (PR — merge-base compare)")
    for gate in GATES:
        assert f"make {gate} " in step
    for base_variable in ("COUPLING_BASE", "SUPPRESSION_BASE", "LAYERS_BASE"):
        assert f'{base_variable}="--base-ref ${{BASE}} --require-base"' in step
    assert 'DESIGN_BASE="--base-ref ${BASE}"' in step
    assert 'GOAL_BASE="--base-ref ${BASE}"' in step
    assert "--allow-ci-write" not in step


def test_main_step_runs_every_baseline_gate_as_a_tripwire() -> None:
    step = workflow_step("OO ratchet (main — post-merge tripwire)")
    for base_variable in (
        "OO_BASE",
        "COUPLING_BASE",
        "SUPPRESSION_BASE",
        "LAYERS_BASE",
    ):
        line = next(line for line in step.splitlines() if f"{base_variable}=" in line)
        assert "--base-ref HEAD~1 --require-base" in line
        assert "--tripwire" in line
    assert 'DESIGN_BASE="--base-ref HEAD~1"' in step
    assert 'GOAL_BASE="--base-ref HEAD~1"' in step
    assert "--allow-ci-write" not in step


def test_goal_targets_name_every_check_and_only_tighten() -> None:
    goal = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["oo-ratchet"][
        "goal"
    ]
    assert set(goal) == {
        "layers",
        "design",
        "design-advisory",
        "oo",
        "coupling",
        "suppressions",
    }
    for name in ("layers", "design", "oo", "coupling", "suppressions"):
        assert goal[name]["mode"] == "enforce"


@pytest.mark.parametrize(
    ("module", "expected"),
    [
        ("punt_vox.cli_music", "entry"),
        ("punt_vox.client", "adapters"),
        ("punt_vox.client_errors", "domain"),
        ("punt_vox.core", "application"),
        ("punt_vox.voxd.voice_agent.session", "adapters"),
        ("punt_vox.undeclared", None),
    ],
)
def test_design_layer_boundaries(
    module: str,
    expected: str | None,  # None means the module matches no layer.
) -> None:
    layers = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["oo-ratchet"][
        "layers"
    ]
    actual = next(
        (
            layer
            for layer, patterns in layers.items()
            if any(fnmatchcase(module, pattern) for pattern in patterns)
        ),
        None,
    )
    assert actual == expected
