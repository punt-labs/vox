"""Tell a slash command typed into a harness from a task the person gave it."""

from __future__ import annotations

import re
from typing import Final, final

__all__ = ["SlashCommand"]

# A path such as `/usr/bin/python` or `/README.md` has a slash or a dot inside its
# first word, so it is a task that mentions a path, not a command. A prompt like
# "/etc is broken" is read as a command because text alone cannot tell it from
# "/clear"; the cost is that the previous goal stays.
_COMMAND: Final = re.compile(r"\s*/[\w:-]+(\s|$)")


@final
class SlashCommand:
    """A slash command is the person driving the harness, never a goal.

    `/vox:call` is what places a call, so it must not be what the call opens on.
    """

    __slots__ = ()

    @staticmethod
    def is_typed(prompt: str) -> bool:
        """Return whether the prompt starts with a slash command."""
        return _COMMAND.match(prompt) is not None
