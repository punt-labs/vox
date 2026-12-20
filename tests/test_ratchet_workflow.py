"""Lock the ratchet wiring: the make targets, the CI steps and the goal tables."""

from __future__ import annotations

import os
import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/lint.yml"
MAKEFILE = ROOT / "Makefile"
PR_STEP = "OO ratchet (PR — merge-base compare)"
MAIN_STEP = "OO ratchet (main — post-merge tripwire)"
# Each gate's make target and the command its recipe must run.
GATES = {
    "check-oo": "uv run oo-ratchet oo check",
    "check-coupling": "uv run oo-ratchet coupling check",
    "check-suppressions": "uv run oo-ratchet suppressions check",
    "check-layers": "uv run oo-ratchet layers check",
    "check-design": "uv run oo-ratchet design $(DESIGN_VERB)",
    "check-design-rings": "uv run oo-ratchet design check",
    "check-goal": "uv run oo-ratchet goal show",
}
GOAL_CHECKS = ("layers", "design", "oo", "coupling", "suppressions")
# The most gaps each check may be allowed. `goal show --base-ref` only warns
# when an allow rises, so this ceiling is what makes a raise a visible edit to
# a test. Lower an allow in pyproject.toml and lower its ceiling here with it;
# raise one only for an audited exception, in the same commit as the exception.
ALLOWANCE_CEILING = {
    "layers": 2,
    "design": 25,
    "design-advisory": 511,
    "oo": 1,
    "coupling": 94,
    "suppressions": 61,
}
# Anything that would let a failing gate leave its step green.
NEUTRALISERS = ("||", "; true", "set +e", "continue-on-error", "DESIGN_VERB")
POLICY_FLAG = "--allow-config-change"
DESIGN_LAYERS_ARG = 'DESIGN_LAYERS="${DESIGN_LAYERS}"'


def make_check_line() -> str:
    return next(
        line for line in MAKEFILE.read_text().splitlines() if line.startswith("check:")
    )


def recipe(target: str) -> list[str]:
    """Return the recipe lines of one Makefile target."""
    lines = MAKEFILE.read_text().splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(f"{target}:"))
    body: list[str] = []
    for line in lines[start + 1 :]:
        if not line.startswith("\t"):
            break
        body.append(line)
    return body


def workflow_step(name: str) -> str:
    """Return one workflow step's text, without YAML comments or later steps."""
    source = "\n".join(
        line
        for line in WORKFLOW.read_text().splitlines()
        if not line.lstrip().startswith("#")
    )
    return source.split(f"      - name: {name}\n", 1)[1].split("\n      - ", 1)[0]


def make_lines(step: str, gate: str) -> list[str]:
    return [line.strip() for line in step.splitlines() if f"make {gate} " in line]


def test_full_report_includes_non_gating_design_scan() -> None:
    report = MAKEFILE.read_text().split("\nreport:", 1)[1].split("\nformat:", 1)[0]
    assert "\t-uv run oo-ratchet design list src/punt_vox/\n" in report


def test_make_check_runs_every_ratchet_gate() -> None:
    check = make_check_line().split(":", 1)[1].split("##", 1)[0].split()
    for gate in GATES:
        assert gate in check


@pytest.mark.parametrize(("gate", "command"), GATES.items())
def test_gate_recipe_runs_its_ratchet_and_cannot_ignore_failure(
    gate: str, command: str
) -> None:
    first = recipe(gate)[0]
    assert first.startswith(f"\t{command} ")
    assert not first.lstrip("\t").startswith("-")
    for neutraliser in ("||", "; true"):
        assert neutraliser not in first


@pytest.mark.subprocess
@pytest.mark.parametrize("hostile", ["diff", "list", ""])
def test_design_gate_runs_check_whatever_the_environment_says(hostile: str) -> None:
    result = subprocess.run(
        ["make", "-n", "check-design"],
        cwd=ROOT,
        env={**os.environ, "DESIGN_VERB": hostile},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "oo-ratchet design check src/punt_vox/" in result.stdout


@pytest.mark.subprocess
def test_design_verb_can_still_be_lowered_on_the_command_line() -> None:
    result = subprocess.run(
        ["make", "-n", "check-design", "DESIGN_VERB=diff"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert "oo-ratchet design diff src/punt_vox/" in result.stdout


def test_removed_design_shadow_target_is_gone_everywhere() -> None:
    assert "design-shadow" not in MAKEFILE.read_text()
    assert "design-shadow" not in WORKFLOW.read_text()


def test_pull_request_step_compares_every_gate_with_the_merge_base() -> None:
    step = workflow_step(PR_STEP)
    assert "if: github.event_name == 'pull_request'" in step
    assert 'OO_ARGS="--base-ref ${BASE} --require-base"' in step
    assert 'make check-oo OO_BASE="${OO_ARGS}"' in step
    for gate, base_variable in (
        ("check-coupling", "COUPLING_BASE"),
        ("check-suppressions", "SUPPRESSION_BASE"),
    ):
        assert make_lines(step, gate) == [
            f'make {gate} {base_variable}="--base-ref ${{BASE}} --require-base"'
        ]
    assert 'LAYERS_ARGS="--base-ref ${BASE} --require-base"' in step
    assert make_lines(step, "check-layers") == [
        'make check-layers LAYERS_BASE="${LAYERS_ARGS}"'
    ]
    assert make_lines(step, "check-design") == [
        'make check-design DESIGN_BASE="--base-ref ${BASE}" ' + DESIGN_LAYERS_ARG
    ]
    assert make_lines(step, "check-design-rings") == [
        'make check-design-rings DESIGN_BASE="--base-ref ${BASE}"'
    ]
    assert make_lines(step, "check-goal") == [
        'make check-goal GOAL_BASE="--base-ref ${BASE}"'
    ]
    for neutraliser in NEUTRALISERS:
        assert neutraliser not in step
    assert "--allow-ci-write" not in step


def test_main_step_runs_every_gate_against_the_previous_commit() -> None:
    step = workflow_step(MAIN_STEP)
    assert "if: github.event_name == 'push'" in step
    # `check-oo` also waives the must-improve rule after a merge; the other
    # baseline gates take the same three options and nothing else.
    for gate, base_variable, extra in (
        ("check-oo", "OO_BASE", " --allow-no-improvement"),
        ("check-coupling", "COUPLING_BASE", ""),
        ("check-suppressions", "SUPPRESSION_BASE", ""),
    ):
        options = f"--base-ref HEAD~1 --require-base{extra} --tripwire"
        assert make_lines(step, gate) == [f'make {gate} {base_variable}="{options}"']
    assert 'LAYERS_ARGS="--base-ref HEAD~1 --require-base --tripwire"' in step
    assert make_lines(step, "check-layers") == [
        'make check-layers LAYERS_BASE="${LAYERS_ARGS}"'
    ]
    assert make_lines(step, "check-design") == [
        'make check-design DESIGN_BASE="--base-ref HEAD~1" ' + DESIGN_LAYERS_ARG
    ]
    assert make_lines(step, "check-design-rings") == [
        'make check-design-rings DESIGN_BASE="--base-ref HEAD~1"'
    ]
    assert make_lines(step, "check-goal") == [
        'make check-goal GOAL_BASE="--base-ref HEAD~1"'
    ]
    for neutraliser in NEUTRALISERS:
        assert neutraliser not in step
    assert "--allow-ci-write" not in step


def branch(step: str, opener: str) -> str:
    """Return the text of the ``if`` block that ``opener`` starts."""
    return step.split(opener, 1)[1].split("\n          fi", 1)[0]


PR_LABEL_TEST = 'if [ "${LAYERS_POLICY_CHANGE}" = "true" ]; then'


def test_only_the_labelled_pull_request_may_change_the_layer_policy() -> None:
    step = workflow_step(PR_STEP)
    label = "contains(github.event.pull_request.labels.*.name, 'layers-policy-change')"
    assert f"LAYERS_POLICY_CHANGE: ${{{{ {label} }}}}" in step
    labelled = branch(step, PR_LABEL_TEST)
    assert step.count(POLICY_FLAG) == labelled.count(POLICY_FLAG) == 1
    assert 'LAYERS_ARGS="${LAYERS_ARGS} --allow-config-change"' in labelled
    assert 'git show "${BASE}:pyproject.toml" > "${DESIGN_LAYERS}"' in labelled
    assert 'DESIGN_LAYERS=""' in step.split(PR_LABEL_TEST, 1)[0]


def test_the_tripwire_takes_the_policy_flag_only_from_the_merged_pr() -> None:
    """The flag never appears in the step; only layers_allowance.py prints it."""
    step = workflow_step(MAIN_STEP)
    assert POLICY_FLAG not in step
    assert "uv run python tools/layers_allowance.py" in step
    allowed = branch(step, 'if [ -n "${allow}" ]; then')
    assert 'LAYERS_ARGS="${LAYERS_ARGS} ${allow}"' in allowed
    assert 'git show "HEAD~1:pyproject.toml" > "${DESIGN_LAYERS}"' in allowed
    assert 'DESIGN_LAYERS=""' in step.split("if pulls=", 1)[0]


def test_pull_requests_rerun_when_the_label_changes() -> None:
    text = WORKFLOW.read_text()
    assert "types: [opened, synchronize, reopened, labeled, unlabeled]" in text
    assert "pull-requests: read" in text


def test_design_layers_is_never_read_from_the_environment() -> None:
    assert "\nDESIGN_LAYERS =\n" in MAKEFILE.read_text()


def test_goal_allowances_stay_at_or_under_their_ceiling() -> None:
    goal = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["oo-ratchet"][
        "goal"
    ]
    assert set(goal) == {*GOAL_CHECKS, "design-advisory"}
    for name in GOAL_CHECKS:
        assert goal[name]["mode"] == "enforce"
    for name in (*GOAL_CHECKS, "design-advisory"):
        allow = goal[name]["allow"]
        assert isinstance(allow, int)
        assert not isinstance(allow, bool)
        assert 0 <= allow <= ALLOWANCE_CEILING[name]
    # The tool refuses `enforce` on this table: it reports and never fails.
    assert "mode" not in goal["design-advisory"]


def layer_of(module: str) -> str | None:
    """Return the layer whose longest prefix matches ``module``.

    ``None`` is the answer the gate gives too: the module matches no prefix.
    Prefixes are exact names relative to the namespace, so ``client`` claims
    ``client`` and ``client.x`` but never ``client_errors``.
    """
    layers = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["oo-ratchet"][
        "layers"
    ]
    relative = module.removeprefix("punt_vox.")
    matches = [
        (len(prefix), layer)
        for layer, spec in layers.items()
        for prefix in spec["prefixes"]
        if relative == prefix or relative.startswith(f"{prefix}.")
    ]
    return max(matches)[1] if matches else None


@pytest.mark.parametrize(
    ("module", "expected"),
    [
        ("punt_vox.cli_music", "cli_entry"),
        ("punt_vox.client", "client_adapters"),
        ("punt_vox.client_errors", "core_domain"),
        ("punt_vox.tts_client", "daemon_application"),
        ("punt_vox.text_splitter", "daemon_application"),
        ("punt_vox.voxd.app_factory", "testing"),
        ("punt_vox.voxd.voice_agent.session", "daemon_adapters"),
        ("punt_vox.voxd.dedup", "daemon_domain"),
        ("punt_vox.undeclared", None),
    ],
)
def test_design_layer_boundaries(
    module: str,
    expected: str | None,  # None means the module matches no layer.
) -> None:
    assert layer_of(module) == expected
