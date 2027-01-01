"""Place one real scripted `vox call` and judge what the agent did.

Run through ``make verify-call``. It spends ElevenLabs credits and plays audio
on the voxd's machine, so it is never part of ``make check``. The call goes
through the voxd that ``vox`` itself would use, whose address is printed first, to
the real ElevenLabs agent. The caller's turns are generated here with ``say`` or
``espeak-ng``, whichever is installed, and ``ffmpeg``, so no audio is committed.
Some calls start read-only workers; any that the agent left behind is stopped
afterwards.

To compare two prompts, run ``verify_call.py --repeat N complete workers
clear-stop`` against a private voxd of each and compare the totals it prints last.
Between the calls of a repeat, the workers of the last call are discarded with
their worktrees.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Final, Self, cast, final
from urllib.parse import urlsplit

from verify_actions import ActionJudge, add_up, not_judged
from verify_judge import (
    TIMEOUT_EXIT,
    HandoffJudge,
    Judge,
    SessionJudge,
    Verdict,
    is_final,
)
from verify_script import (
    HANDOFF_MARKER,
    HANDOFF_QUESTION,
    PCM_BYTES_PER_S,
    Scenario,
    Turn,
    launch_timeout_s,
    plan_timeout_s,
    script_plan,
)
from verify_workers import Cleanup, WorkerFleet

from punt_vox.client.endpoint import VoxdEndpoint
from punt_vox.core.client_errors import VoxdConnectionError
from punt_vox.plugins.claude_code.hook_context_client import HookContextClient

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = [
    "SCENARIOS",
    "CallRun",
    "Trace",
    "is_live",
    "load_trace",
    "main",
    "trace_path",
]

_STOP_TIMEOUT_S: Final = 30
_CALL_ID: Final = re.compile(r"^call: ([0-9a-f]{32})$", re.M)
_SCRIPTED: Final = {
    "complete": Scenario.complete,
    "partial": Scenario.partial,
    "seed": Scenario.seed,
    "history": Scenario.history,
    "workers": Scenario.workers,
    "clear-stop": Scenario.clear_stop,
}
SCENARIOS: Final = ("delegation", *_SCRIPTED)
_NOT_SET_UP: Final = 4  # The exit status of a call that was never launched.
_NAMES: Final = ", ".join(SCENARIOS)
_SPEECH: Final = ("say", "espeak-ng")  # macOS, then Linux.
_KEYS_ENV: Final = Path.home() / ".punt-labs" / "vox" / "keys.env"
_SETTLE_POLLS: Final = 10
_SETTLE_WAIT_S: Final = 2.0


def is_live(status: str) -> bool:
    """Return whether ``vox call status`` text reports a call in progress."""
    first = status.splitlines()[0] if status.strip() else ""
    return first.startswith(("call live", "call connecting"))


def speech_tool() -> str:
    """Return the tool that speaks the caller's turns, or '' if none is installed."""
    return next((tool for tool in _SPEECH if shutil.which(tool)), "")


def trace_path(status: str) -> str:
    """Return the file named by the text's ``trace:`` line, or '' if it has none."""
    for line in status.splitlines():
        if line.startswith("trace: "):
            return line[len("trace: ") :]
    return ""


def call_id_of(launch_output: str) -> str:
    """Return the id a launch printed before it placed its call, or ''."""
    found = _CALL_ID.search(launch_output)
    return found[1] if found else ""


@dataclass(frozen=True, slots=True)
class Trace:
    """The object rows of a call trace, and how many other rows it held."""

    rows: list[dict[str, object]]
    dropped: int  # Rows that were valid JSON but not objects.


def report_of(launch_output: str) -> str:
    """Return the end-of-call report in a launch's output, after its progress lines.

    ``vox call`` prints one status line for each change while it follows the
    call, then the report; the report begins at the last ``call ended`` or
    ``call failed`` line. Without one the whole output stands in.
    """
    lines = launch_output.splitlines()
    for index in range(len(lines) - 1, -1, -1):
        if lines[index].startswith(("call ended", "call failed")):
            return "\n".join(lines[index:]) + "\n"
    return launch_output


def recap_of(report: str) -> str:
    """Say which agent replies named the recorded choice after it was made.

    It is for a reader of a ``complete`` call and decides nothing.
    """
    answer = Scenario.complete().steps[0].heard
    lines = iter(report.splitlines())
    any(x.startswith("user: ") and re.search(answer, x, re.I) for x in lines)
    named = [
        x for x in lines if re.match(r"agent: .*\b(?:evening|option B)\b", x, re.I)
    ]
    return f"replies after the answer that name the choice: {named or 'none'}"


def _print_transcript(report: str) -> None:
    """Print what was said in a passing call; a failed one prints its whole report."""
    print("--- transcript ---")
    for line in report.splitlines():
        if line.startswith(("agent: ", "user: ")):
            print(line)


def prompt_of(status: str) -> str:
    """Return which registered agent took the call, or why that is unknown.

    voxd keeps the registration beside its traces. The hash covers the role, the
    tools and the settings, not the wording that a brief adds for one call.
    """
    store = Path(trace_path(status)).parent.parent / "voice-agent.json"
    try:
        registration: object = json.loads(store.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return f"unknown, no registration beside the trace ({type(exc).__name__})"
    match registration:
        case {"configuration_hash": str() as fingerprint}:
            short = fingerprint[:12]
            return f"registered agent {short} (a brief's own wording is not covered)"
        case _:
            return "unknown, the registration has no hash"


def load_trace(status: str) -> Trace | None:
    """Return the trace named by the status text's ``trace:`` line, if readable.

    Raises:
        ValueError: If a row is not JSON, as a half-written last line is not.
    """
    if not (path := trace_path(status)):
        return None
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return None
    parsed: list[object] = [json.loads(row) for row in text.splitlines() if row.strip()]
    rows = [cast("dict[str, object]", row) for row in parsed if isinstance(row, dict)]
    return Trace(rows, len(parsed) - len(rows))


@final
class CallRun:
    """Generate the caller's audio, place the call, and always stop it."""

    __slots__ = ("_audio_s", "_cleanup", "_directory", "_launched", "_placed")
    _audio_s: float  # How long the generated script plays, once it is built.
    _directory: Path
    _placed: bool  # True once this run started a call; only then may it stop one.
    _cleanup: Cleanup | None  # None until the call has been placed and swept.
    _launched: subprocess.CompletedProcess[str] | None  # None: it never returned.

    def __new__(cls, directory: Path) -> Self:
        """Work inside *directory*, which holds the generated audio and script."""
        self = super().__new__(cls)
        self._directory = directory
        self._placed = False
        self._cleanup = None
        self._launched = None
        self._audio_s = 0.0
        return self

    @property
    def cleanup(self) -> Cleanup:
        """Return what became of the workers the call started.

        Raises:
            ValueError: If no call has been placed and swept yet.
        """
        if self._cleanup is None:
            raise ValueError("no call has been placed")
        return self._cleanup

    def place(
        self, *, search: bool, scenario: Scenario | None = None
    ) -> tuple[str, str]:
        """Return the report of the call this run placed and the launch's output.

        The call's own trace says which workers it started. A launch that
        prints no trace line (killed by its timeout) is recovered from the
        status, which counts only when its trace is named after the id that
        the launch printed. The report is empty when no call can be attributed.

        A *scenario* replaces the delegation script with its own turns and,
        when it has a brief, passes the brief to the call in a file.

        Raises:
            ValueError: If the workers cannot be read before anything is spent,
                or ``vox call`` could not be launched.
        """
        fleet = WorkerFleet.observe()
        launch: subprocess.CompletedProcess[str] | None = None
        printed = failure = ""
        try:
            script = (
                self._script(search=search)
                if scenario is None
                else self._write_script(scenario.plan)
            )
            if scenario is not None and scenario.session_id:
                self._store_session(scenario)
            launch = self._launch(script, search=search, scenario=scenario)
            printed = launch.stdout
        except subprocess.TimeoutExpired as exc:
            failure = f"{type(exc).__name__}: {str(exc)[:200]}"
            printed = self._text(exc.stdout)
        except (subprocess.CalledProcessError, OSError) as exc:
            self._placed = False
            why = f"{type(exc).__name__}: {str(exc)[:200]}"
            raise ValueError(f"the call could not be run ({why})") from exc
        finally:
            self._launched = launch
            mine, status, problems = self._attribute(launch, printed)
            if failure:
                problems.insert(0, f"the call could not be run ({failure})")
            self._cleanup = self._sweep(fleet, mine, problems)
        output = "" if launch is None else launch.stdout + launch.stderr
        return status, output

    @property
    def audio_s(self) -> float:
        """Return how long the generated script plays, 0.0 before it is built."""
        return self._audio_s

    @property
    def placed(self) -> bool:
        """Return whether ``vox call`` was launched, so a failure is past setup."""
        return self._placed

    @property
    def launch_exit(self) -> int | None:  # None: the launch never returned.
        """Return the exit status of ``vox call``, or None when it never returned."""
        return None if self._launched is None else self._launched.returncode

    def _launch(
        self, script: Path, *, search: bool, scenario: Scenario | None
    ) -> subprocess.CompletedProcess[str]:
        if scenario is None:
            timeout = launch_timeout_s(search=search, audio_s=self._audio_s)
            brief: list[str] = []
        else:
            timeout = plan_timeout_s(scenario.plan, self._audio_s)
            brief = self._brief_args(scenario.brief)
        self._placed = True
        return subprocess.run(
            ["timeout", str(timeout), "vox", "call", "--script", str(script), *brief],
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout + 15,
            env=self._environment("" if scenario is None else scenario.session_id),
        )

    @staticmethod
    def _environment(session_id: str = "") -> dict[str, str]:
        """Return the caller's environment with the session the call is placed from.

        ``vox call`` continues the session named by ``CLAUDE_CODE_SESSION_ID``;
        a verification call must open fresh, whatever session started it, unless
        the scenario stores a session of its own and names it here.
        """
        kept = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_SESSION_ID"}
        return {
            **kept,
            **({"CLAUDE_CODE_SESSION_ID": session_id} if session_id else {}),
        }

    @staticmethod
    def _store_session(scenario: Scenario) -> None:
        """Send the scenario's hook events to voxd, as the plugin's hooks would."""
        for sequence, event in enumerate(scenario.session_events, 1):
            payload = {
                "session_id": scenario.session_id,
                "relay_seq": sequence,
                **event,
            }
            asyncio.run(HookContextClient.send_event(payload))

    @staticmethod
    def _text(printed: str | bytes | None) -> str:  # None: nothing was captured.
        """Return what a killed launch had printed, which comes undecoded."""
        return printed.decode() if isinstance(printed, bytes) else printed or ""

    def _attribute(
        self,
        launch: subprocess.CompletedProcess[str] | None,  # None: it never returned.
        printed: str,
    ) -> tuple[str, str, list[str]]:
        """Return this run's call trace, its report and what could not be shown.

        A launch that printed its report named its call and has ended, so there
        is nothing to stop. A scripted call normally ends by ``timeout`` killing
        the launch (exit 124): its call is then found from the status, and a live
        one is hung up. Either way the trace must be named after the id that the
        launch printed; any other call belongs to another session.
        """
        if not (call_id := call_id_of(printed)):
            why = "the launch printed no call id, so nothing was adopted or stopped"
            return "", "", [*self._refusal(launch), why]
        if mine := trace_path(printed):
            return self._adopt(mine, call_id, report_of(printed))
        if refusal := self._refusal(launch):
            return "", "", refusal
        try:
            mine = trace_path(self.status())
        except ValueError as exc:
            return "", "", [f"could not read the call status to find the call: {exc}"]
        return self._adopt(mine, call_id, "")

    @staticmethod
    def _refusal(
        launch: subprocess.CompletedProcess[str] | None,  # None: it never returned.
    ) -> list[str]:
        """Say why a launch that was not killed by its timeout placed no call."""
        if launch is None or launch.returncode == TIMEOUT_EXIT:
            return []
        err = launch.stderr.strip()[:200]
        return [f"vox call exited {launch.returncode} without a report ({err})"]

    def _adopt(
        self, mine: str, call_id: str, report: str
    ) -> tuple[str, str, list[str]]:
        """Return the call with trace *mine*, hung up unless *report* ended it."""
        if call_id not in Path(mine).name:
            return (
                "",
                "",
                [f"call {call_id} could not be found, so nothing was stopped"],
            )
        problems: list[str] = []
        if not report and (fault := self._stop(mine)):
            problems.append(fault)
        return mine, self._read_report(mine, report, problems), problems

    def _read_report(self, mine: str, fallback: str, problems: list[str]) -> str:
        """Return the ended report of call ``mine``, noting in ``problems`` if not."""
        try:
            status = self._settled_status(mine, fallback)
        except ValueError as exc:
            problems.append(f"could not read the call status for the report: {exc}")
            return fallback
        if not status:
            problems.append("another call replaced the status before this report")
        elif is_live(status):
            problems.append("the call is still live; run `vox call stop`")
        elif not is_final(status):
            problems.append("the call never reached an ended status")
        return status

    def _sweep(self, fleet: WorkerFleet, mine: str, problems: list[str]) -> Cleanup:
        """Stop the workers the call's trace names, and name any others."""
        ids: tuple[str, ...] = ()
        if mine:
            try:
                loaded = load_trace(f"trace: {mine}")
            except ValueError as exc:
                problems.append(f"the call trace was unreadable: {exc}")
                loaded = Trace([], 0)
            if loaded is None:
                problems.append(
                    "the call trace could not be read, so its workers are unknown"
                )
                loaded = Trace([], 0)
            if loaded.dropped:
                problems.append(
                    f"the call trace held {loaded.dropped} row(s) that are not objects"
                )
            rows = loaded.rows
            details = [
                cast("dict[str, object]", row["detail"])
                for row in rows
                if row.get("type") == "worker_started"
                and isinstance(row.get("detail"), dict)
            ]
            ids = tuple(
                cast("str", d["worker_id"])
                for d in details
                if isinstance(d.get("worker_id"), str)
            )
        found = fleet.sweep(ids)
        return replace(found, problems=(*problems, *found.problems))

    def _brief_args(self, brief: dict[str, object] | None) -> list[str]:
        """Write the brief for ``--brief``; no arguments for a call without one."""
        if brief is None:
            return []
        path = self._directory / "brief.json"
        path.write_text(json.dumps(brief), encoding="utf-8")
        return ["--brief", str(path)]

    def _script(self, *, search: bool) -> Path:
        return self._write_script(script_plan(search=search))

    def _write_script(self, plan: list[Turn]) -> Path:
        rows: list[str] = []
        audio_bytes = 0
        for index, turn in enumerate(plan):
            pcm = self._pcm(index, turn.text, turn.pause_s)
            audio_bytes += pcm.stat().st_size
            rows.append(
                json.dumps(
                    {
                        "pcm_path": pcm.name,
                        "pause_s": 0 if not turn.text else turn.pause_s,
                    }
                )
            )
        self._audio_s = audio_bytes / PCM_BYTES_PER_S
        script = self._directory / "script.jsonl"
        script.write_text("\n".join(rows) + "\n")
        return script

    def _pcm(self, index: int, text: str, pause_s: int) -> Path:
        pcm = self._directory / f"turn{index}.pcm"
        if not text:  # Silence: 16 kHz mono s16le zeros for the lead-in.
            pcm.write_bytes(bytes(16000 * 2 * pause_s))
            return pcm
        tool = speech_tool()
        kind, flag = ("aiff", "-o") if tool == "say" else ("wav", "-w")
        spoken = self._directory / f"turn{index}.{kind}"
        subprocess.run([tool, flag, str(spoken), text], check=True)
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-loglevel",
                "error",
                "-i",
                str(spoken),
                "-ar",
                "16000",
                "-ac",
                "1",
                "-f",
                "s16le",
                str(pcm),
            ],
            check=True,
        )
        return pcm

    def _settled_status(self, mine: str, fallback: str) -> str:
        """Return the ended report of the call whose trace is ``mine``.

        A status naming a different trace belongs to another call, and then
        ``fallback`` (the launch's own report, or '') stands in.
        """
        status = self.status()
        for _ in range(_SETTLE_POLLS):
            theirs = trace_path(status)
            if theirs and theirs != mine:
                return fallback
            if is_final(status) and theirs == mine:
                return status
            time.sleep(_SETTLE_WAIT_S)
            status = self.status()
        return status if trace_path(status) == mine else fallback

    @staticmethod
    def status() -> str:
        """Return the status text after the call, which is the full report.

        Raises:
            ValueError: If ``vox call status`` failed or timed out, so that a
                failed read is never mistaken for an idle daemon.
        """
        try:
            done = subprocess.run(
                ["timeout", str(_STOP_TIMEOUT_S), "vox", "call", "status"],
                capture_output=True,
                text=True,
                check=False,
                timeout=_STOP_TIMEOUT_S + 5,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            raise ValueError(f"vox call status failed ({type(exc).__name__})") from exc
        if done.returncode != 0:
            detail = done.stderr.strip()[:200] or "no stderr"
            raise ValueError(
                f"vox call status failed (exit {done.returncode}: {detail})"
            )
        return done.stdout

    def _stop(self, mine: str) -> str:
        """Hang up the live call whose trace is ``mine``; return what went wrong.

        ``vox call stop`` stops whatever call is live, so it runs only while the
        live status still names this run's call. A stop that fails because the
        call ended in the meantime is not a failure.
        """
        try:
            if not self._is_mine_and_live(mine):
                return ""
            done = subprocess.run(
                ["timeout", str(_STOP_TIMEOUT_S), "vox", "call", "stop"],
                capture_output=True,
                text=True,
                check=False,
            )
            if done.returncode == 0 or not self._is_mine_and_live(mine):
                return ""
        except ValueError as exc:
            return (
                "could not read the call status to hang up; "
                f"run `vox call stop` ({exc})"
            )
        detail = done.stderr.strip()[:200] or "no stderr"
        return f"vox call stop failed (exit {done.returncode}: {detail})"

    def _is_mine_and_live(self, mine: str) -> bool:
        """Return whether the live call is the one with trace ``mine``.

        Raises:
            ValueError: If the status cannot be read.
        """
        if not mine:
            return False
        status = self.status()
        return trace_path(status) == mine and is_live(status)


def _search_configured() -> bool:
    if os.environ.get("EXA_API_KEY", "").strip():
        return True
    try:
        text = _KEYS_ENV.read_text(encoding="utf-8")
    except OSError:
        return False
    return any(
        line.strip().startswith("EXA_API_KEY=") and line.split("=", 1)[1].strip()
        for line in text.splitlines()
    )


def _run_delegation(*, search: bool) -> RunResult:
    """Place the delegation call, print each verdict; return the result."""
    with tempfile.TemporaryDirectory(prefix="verify-call-") as directory:
        run = CallRun(Path(directory))
        try:
            report, output = run.place(search=search)
        except ValueError as exc:
            if not run.placed:
                print(f"FAIL setup: {exc}")
                return RunResult("delegation", _NOT_SET_UP)
            print(f"FAIL run: {exc}")
            return RunResult("delegation", 1)
    trace_problem = ""
    try:
        loaded = load_trace(report)
    except ValueError as exc:
        loaded = None
        trace_problem = f"trace unreadable ({exc})"
    trace = None if loaded is None else loaded.rows
    verdicts = Judge(
        report,
        output,
        search_key=search,
        trace=trace,
        cleanup=run.cleanup,
        launch_exit=run.launch_exit,
    ).verdicts()
    for verdict in verdicts:
        print(f"{verdict.status} {verdict.name}: {verdict.why}")
    failed = [v.name for v in verdicts if v.status == "FAIL"]
    if trace_problem:
        print(f"FAIL run: {trace_problem}")
        failed.append("trace")
    if failed:
        print(f"verify-call FAILED: {', '.join(failed)}")
        print("--- call report ---")
        print(report)
        print("--- launch output ---")
        print(output)
        return RunResult("delegation", 1, cleanup=run.cleanup)
    _print_transcript(report)
    skipped = [v.name for v in verdicts if v.status == "SKIP"]
    print(
        f"verify-call passed ({len(skipped)} skipped: {', '.join(skipped) or 'none'})"
    )
    return RunResult("delegation", 0, cleanup=run.cleanup)


@dataclass(frozen=True, slots=True)
class RunResult:
    """One placed call: its exit status and how the agent treated the turns."""

    name: str
    code: int
    counts: Counter[str] | None = None  # None: the call was not judged by turns.
    cleanup: Cleanup | None = None  # None: the call's workers are unknown.

    @property
    def placed(self) -> bool:
        """Return whether ``vox call`` was launched."""
        return self.code != _NOT_SET_UP


def _verdicts(
    scenario: Scenario,
    report: str,
    output: str,
    trace: list[dict[str, object]] | None,  # None: no trace was read.
) -> list[Verdict]:
    """Return the scenario's expectations of the handoff or the session."""
    match scenario.name:
        case "complete" | "partial" as kind:
            return HandoffJudge(
                report,
                kind,
                question=HANDOFF_QUESTION,
                marker=HANDOFF_MARKER,
                trace=trace,
            ).verdicts()
        case "seed" | "history" as kind:
            return SessionJudge(f"{report}\n{output}", kind, trace=trace).verdicts()
        case _:
            return []


def _run_scripted(scenario: Scenario) -> RunResult:
    """Place one scripted call, judge it and print each verdict."""
    with tempfile.TemporaryDirectory(prefix="verify-call-") as directory:
        run = CallRun(Path(directory))
        try:
            report, output = run.place(search=False, scenario=scenario)
        except ValueError as exc:
            print(f"FAIL {'run' if run.placed else 'setup'}: {exc}")
            return RunResult(scenario.name, 1 if run.placed else _NOT_SET_UP)
        cleanup = run.cleanup
    print(f"prompt: {prompt_of(report)}")
    try:
        loaded = load_trace(report)
    except ValueError as exc:
        print(f"FAIL run: trace unreadable ({exc})")
        return RunResult(scenario.name, 1, cleanup=cleanup)
    trace = None if loaded is None else loaded.rows
    verdicts = _verdicts(scenario, report, output, trace)
    counts: Counter[str] | None = None  # None: nothing was judged by turns.
    if scenario.steps:
        try:
            judged = ActionJudge(report, trace or [], scenario.steps)
        except ValueError as exc:
            verdicts.append(Verdict("turns", "FAIL", f"not judged: {exc}"))
        else:
            verdicts += judged.verdicts()
            counts = judged.counts
    if faults := cleanup.faults():
        # A passing report does not excuse a worker the agent left running.
        verdicts.append(Verdict("cleanup", "FAIL", "; ".join(faults)))
    for verdict in verdicts:
        print(f"{verdict.status} {scenario.name}: {verdict.name}: {verdict.why}")
    if scenario.name == "complete":
        print(recap_of(report))
    failed = [v.name for v in verdicts if v.status == "FAIL"]
    if failed:
        print(f"verify-call {scenario.name} FAILED: {', '.join(failed)}")
        print("--- call report ---")
        print(report)
        print("--- launch output ---")
        print(output)
        return RunResult(scenario.name, 1, counts, cleanup)
    _print_transcript(report)
    print(f"verify-call {scenario.name} passed")
    return RunResult(scenario.name, 0, counts, cleanup)


def _scenario(name: str, *, search: bool) -> RunResult:
    if name == "delegation":
        return _run_delegation(search=search)
    return _run_scripted(_SCRIPTED[name]())


def _discard_workers(result: RunResult) -> str:
    """Remove the workers a call started; return why the next may not be placed."""
    if result.cleanup is None:
        return "its workers are unknown"
    return WorkerFleet.discard(result.cleanup)


def _print_totals(results: list[RunResult], asked: list[str]) -> None:
    """Print how many calls each scenario got and how many turns got each result.

    A call that could not be judged has all its turns counted as not judged.
    """
    for name in dict.fromkeys(asked):
        placed = [r for r in results if r.name == name and r.placed]
        passed = sum(r.code == 0 for r in placed)
        line = f"totals {name}: calls asked for {asked.count(name)}"
        line += f", placed {len(placed)}"
        steps = _SCRIPTED[name]().steps if name in _SCRIPTED else ()
        if not steps:
            print(f"{line}, passed {passed}")
            continue
        unread = not_judged(steps)
        judged = sum(r.counts is not None for r in placed)
        total = sum((r.counts or unread for r in placed), Counter[str]())
        turns = add_up(total, len(placed) * unread.total())
        print(f"{line}, judged {judged}, passed {passed}; {turns}")


def _voxd_address() -> str:
    """Return the host and port that ``vox`` will connect to.

    The URI's query is left out because it carries the token.

    Raises:
        VoxdConnectionError: If no voxd can be found.
    """
    return urlsplit(VoxdEndpoint(None, None, None).uri()).netloc


def main(scenarios: Sequence[str] = ("delegation",), *, repeat: int = 1) -> int:
    """Place the named scenarios *repeat* times, then print the totals.

    ``delegation`` is workers, docs and search; ``complete`` and ``partial`` are
    briefed calls judged on their handoff; ``workers`` and ``clear-stop`` stop
    one of two workers.
    A single round stops at the first scenario that does not pass. A repeated one
    goes on, because its totals are the result. Between its calls the workers of
    the last call are discarded, so that each call finds the same start. It stops
    on any cleanup problem, or when a call could not be set up. Exits non-zero on
    any FAIL.
    """
    if unknown := next((n for n in scenarios if n not in SCENARIOS), None):
        print(f"FAIL usage: unknown scenario {unknown!r}; one of: {_NAMES}")
        return 2
    missing = [tool for tool in ("ffmpeg", "vox", "timeout") if not shutil.which(tool)]
    if not (speech := speech_tool()):
        missing.insert(0, f"a speech tool ({' or '.join(_SPEECH)})")
    if missing:
        print(f"FAIL setup: missing {', '.join(missing)}")
        return 2
    try:
        print(f"calling through voxd at {_voxd_address()}", flush=True)
    except VoxdConnectionError as exc:
        print(f"FAIL setup: {exc}")
        return 2
    print(f"the caller speaks through {speech}", flush=True)
    try:
        live = is_live(CallRun.status())
    except ValueError as exc:
        print(f"FAIL setup: could not read the call status ({exc})")
        return 3
    if live:
        print("FAIL setup: a call is already live; refusing to run or stop it")
        return 3
    search = _search_configured()
    asked = list(scenarios) * repeat
    results: list[RunResult] = []
    fault = ""
    for name in asked:
        if results and repeat > 1 and (fault := _discard_workers(results[-1])):
            print(f"FAIL repeat: stopped after {results[-1].name}: {fault}")
            break
        results.append(_scenario(name, search=search))
        if (code := results[-1].code) and (repeat == 1 or code != 1):
            break
    _print_totals(results, asked)
    return next((r.code for r in reversed(results) if r.code), int(bool(fault)))


def _round_count(text: str) -> int:
    if (rounds := int(text)) < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return rounds


def _from_command_line(words: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(description="Place real scripted calls.")
    parser.add_argument("scenarios", nargs="*", help=f"any of: {_NAMES}; default all")
    parser.add_argument(
        "--repeat", type=_round_count, default=1, help="rounds to run (default 1)"
    )
    options = parser.parse_args(words)
    names = cast("list[str]", options.scenarios)
    return main(names or SCENARIOS, repeat=cast("int", options.repeat))


if __name__ == "__main__":
    sys.exit(_from_command_line(sys.argv[1:]))
