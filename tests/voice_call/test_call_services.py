"""The launcher takes what every call shares as one object."""

from __future__ import annotations

import inspect

from punt_vox.daemon.voice_call.launcher import CallLauncher


def test_the_launcher_constructor_takes_at_most_four_positional_parameters() -> None:
    parameters = inspect.signature(CallLauncher.__new__).parameters.values()
    positional = [
        p for p in parameters if p.kind is p.POSITIONAL_OR_KEYWORD and p.name != "cls"
    ]
    assert len(positional) <= 4, [p.name for p in positional]
