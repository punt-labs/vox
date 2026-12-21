"""Tests for CliOutput, the formatter paired with the flags that configure it."""

from __future__ import annotations

import dataclasses

import pytest

from punt_vox.cli.cli_output import CliOutput
from punt_vox.cli.io import OutputFlags
from punt_vox.core.output_formatter import OutputFormatter


class TestCliOutput:
    def test_holds_the_formatter_its_flags_configure(self) -> None:
        formatter = OutputFormatter()
        flags = OutputFlags(formatter)
        output = CliOutput(formatter, flags)

        assert output.formatter is formatter
        assert output.flags is flags

    def test_is_frozen(self) -> None:
        formatter = OutputFormatter()
        output = CliOutput(formatter, OutputFlags(formatter))

        with pytest.raises(dataclasses.FrozenInstanceError):
            output.__setattr__("formatter", OutputFormatter())
