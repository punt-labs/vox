"""One steering request: words for a worker and the prompt they answer."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Self

from punt_vox.daemon._parse import parse_optional_int, parse_required_str

if TYPE_CHECKING:
    from punt_vox.daemon.workers.steering_types import DecisionChoice, SteerReceipt


@dataclass(frozen=True, slots=True)
class SteerRequest:
    """Words for one worker, with the prompt they answer when they answer one."""

    worker_id: str
    words: str
    urgent: bool = False
    choice: DecisionChoice | None = None  # None submits ordinary follow-up text.
    prompt_epoch: int | None = None  # None binds direct control to the live prompt.
    prompt_seq: int | None = None  # None is ordinary text, not a permission answer.

    @classmethod
    def from_wire(cls, msg: dict[str, object]) -> Self:
        """Build a request from a ``worker_steer`` frame; raise on a malformed one.

        Raises:
            ValueError: If ``urgent`` is not a bool or ``choice`` is not
                ``approve`` or ``deny``.
        """
        urgent = msg.get("urgent", False)
        if not isinstance(urgent, bool):
            raise ValueError("urgent must be a bool")
        choice = msg.get("choice")
        if choice is not None and choice not in ("approve", "deny"):
            raise ValueError("choice must be approve or deny")
        return cls(
            parse_required_str(msg, "worker_id"),
            parse_required_str(msg, "words"),
            urgent,
            choice,
            parse_optional_int(msg, "prompt_epoch"),
            parse_optional_int(msg, "prompt_seq"),
        )

    def receipt(self, seq: int | None) -> SteerReceipt:  # None: no input heard yet.
        """Report what became of this request once the worker heard it or not."""
        return {
            "worker_id": self.worker_id,
            "heard": seq is not None,
            "receipt_seq": seq,
            "urgent": self.urgent,
            "choice": self.choice,
        }
