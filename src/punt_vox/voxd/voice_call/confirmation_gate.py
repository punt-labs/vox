"""Hold consequential requests until the person confirms each one aloud."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Final, Self, cast, final

from punt_vox.voxd.voice_call.agent_speech import AgentSpeech
from punt_vox.voxd.voice_call.spoken_answer import SpokenAnswer
from punt_vox.voxd.voice_call.spoken_words import SpokenWords

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.voxd.voice_call.provenance import CallProvenance

__all__ = ["ConfirmationGate"]

_PENDING: Final = 8  # How many held requests are kept.
_INSTRUCTION: Final = (
    "Read voxd_readback to the person aloud, word for word, then wait for "
    "their answer. Do nothing else and do not call this tool again until "
    "they have answered."
)
_RETRY: Final = (
    "The read-back was not heard as written. Say voxd_readback again, word for "
    "word, then wait for the person's yes. Do nothing else and do not call this "
    "tool again until they have answered."
)


@final
class _Pending:
    """One held request: its read-back, the replies that said it, its clearance.

    The evidence is kept per instance: a request dropped by a spoken no takes
    its evidence with it, so a retried request starts with none.
    """

    __slots__ = (
        "_cleared_at",
        "_early_yes",
        "_key",
        "_meant",
        "_readback",
        "_replies",
        "_said_in",
    )
    _key: str
    _readback: str
    _meant: tuple[str, ...]  # The spoken words a reply must hold to count.
    _said_in: set[object]  # The replies whose words held the read-back.
    _cleared_at: int | None  # The taint epoch the person's yes was given in.
    _replies: int  # How many agent replies came since the request was held.
    _early_yes: int | None  # The epoch of a yes given before the read-back counted.

    def __new__(cls, key: str, readback: str, substance: str) -> Self:
        """Hold a request whose read-back has not been spoken yet.

        Only the ``substance`` must be heard: a yes that barges in over the
        closing invitation still follows everything the request does.
        """
        self = super().__new__(cls)
        self._key, self._readback = key, readback
        self._meant = SpokenWords.tokens(substance)
        self._said_in, self._cleared_at = set(), None
        self._replies, self._early_yes = 0, None
        return self

    @property
    def key(self) -> str:
        """Return the canonical key of the held request."""
        return self._key

    @property
    def readback(self) -> str:
        """Return the daemon's text for the held request."""
        return self._readback

    @property
    def spoken(self) -> bool:
        """Return whether a surviving reply said the read-back."""
        return bool(self._said_in)

    @property
    def has_clearance(self) -> bool:
        """Return whether a yes was ever recorded, current or revoked."""
        return self._cleared_at is not None

    @property
    def was_replied_to(self) -> bool:
        """Return whether the agent has spoken since the request was held."""
        return self._replies > 0

    def said_in(self, reply: object, said: tuple[str, ...]) -> None:
        """Take ``reply`` as evidence when its spoken words hold the substance."""
        self._replies += 1
        if SpokenWords.contains(said, self._meant):
            self._said_in.add(reply)

    def is_retry_of(self, readback: str) -> bool:
        """Return whether the agent spoke since this hold but never read it back."""
        return self._readback == readback and self._replies > 0 and not self.spoken

    def keep_early_yes(self, epoch: int) -> None:
        """Keep a yes given before the read-back counted, for one retry of it."""
        self._early_yes = epoch

    def spend_early_yes(self, epoch: int) -> None:
        """Clear the request with a kept yes if the read-back now counts."""
        if self.spoken and self._early_yes == epoch:
            self._cleared_at, self._early_yes = epoch, None

    def forget(self, reply: object) -> None:
        """Drop ``reply`` as evidence: it was cut off or corrected."""
        self._said_in.discard(reply)

    def clear(self, epoch: int) -> None:
        """Record the person's yes, given while the taint was at ``epoch``."""
        self._cleared_at = epoch

    def is_cleared(self, epoch: int) -> bool:
        """Return whether a yes was given and no untrusted text arrived since."""
        return self._cleared_at == epoch


@final
class ConfirmationGate:
    """Allow a held request to run only after a spoken yes to its own read-back.

    A call-wide flag would let one ordinary reply release whatever injected
    text asked for. Each request is held by its canonical key; the person's yes
    releases only the newest request whose read-back the agent said, once, and
    is void if untrusted text arrived after it. The gate runs before the result
    cache, so a refusal is never stored and cannot be replayed.
    """

    __slots__ = ("_declined", "_pending", "_provenance", "_released", "_speech")
    _provenance: CallProvenance
    _declined: Callable[[str], None] | None  # Told each request a no declined.
    _pending: dict[str, _Pending]
    _released: set[str]  # Keys that ran after a yes; a replay needs no second one.
    _speech: AgentSpeech  # What the agent recently said, for echo detection.

    def __new__(
        cls,
        provenance: CallProvenance,
        *,
        declined: Callable[[str], None] | None = None,  # None: nobody hears of it.
    ) -> Self:
        """Bind the call's provenance and who hears of a declined request."""
        self = super().__new__(cls)
        self._provenance = provenance
        self._declined = declined
        self._pending, self._released = {}, set()
        self._speech = AgentSpeech()
        return self

    def check(
        self, key: str, readback: str, substance: str | None = None
    ) -> str | None:
        """Return ``None`` to run the request, else the result that holds it.

        ``substance`` is the part of ``readback`` the person must hear before a
        yes counts (the whole read-back when omitted).
        """
        if not self._provenance.tainted or key in self._released:
            return None
        epoch = self._provenance.epoch
        pending = self._pending.get(key)
        if pending is not None and pending.is_cleared(epoch):
            del self._pending[key]
            self._released.add(key)
            return None
        retry = pending is not None and pending.is_retry_of(readback)
        self._hold(key, readback, substance or readback)
        return json.dumps(
            {
                "status": "awaiting_confirmation",
                "voxd_readback": readback,
                "instruction": _RETRY if retry else _INSTRUCTION,
            },
            ensure_ascii=False,
        )

    def released(self, key: str) -> bool:
        """Return whether the request already ran after the person's yes."""
        return key in self._released

    def forget(self, key: str) -> None:
        """Forget that ``key`` ran after a yes: the same words are a new request."""
        self._released.discard(key)

    def agent_spoke(self, text: str, response_id: str | None = None) -> None:
        """Note the agent's reply; one that contains a read-back counts as saying it.

        ``response_id`` names the reply so a later correction can find it; a
        reply with none cannot be corrected and stays evidence for good.
        """
        reply: object = response_id if response_id is not None else object()
        self._speech.say(response_id, SpokenAnswer.normalize(text))
        said = SpokenWords.tokens(text)
        for pending in self._pending.values():
            pending.said_in(reply, said)
            pending.spend_early_yes(self._provenance.epoch)

    def agent_corrected(self, text: str, response_id: str) -> None:
        """Replace the reply named ``response_id`` with what was actually spoken.

        An interrupted reply is announced whole and then corrected to the part
        the person heard, possibly after a newer reply. Each held request keeps
        the replies that said its read-back, so a correction takes back only
        that reply's evidence: a request another surviving reply read back stays
        read back, and one read back only in the cut-off words does not.
        """
        self._speech.say(response_id, SpokenAnswer.normalize(text))
        said = SpokenWords.tokens(text)
        for pending in self._pending.values():
            pending.forget(response_id)
            pending.said_in(response_id, said)
            pending.spend_early_yes(self._provenance.epoch)

    def heard(self, text: str) -> None:
        """Apply what the person said to the newest request whose read-back was said."""
        words = SpokenAnswer.normalize(text)
        if not words or self._speech.is_echo(words):
            return
        answer = SpokenAnswer.of(text)
        if answer == "other":
            return
        target = next((p for p in reversed(self._pending.values()) if p.spoken), None)
        if target is None:
            self._keep_yes(answer)
            return
        if answer == "yes":
            target.clear(self._provenance.epoch)
        else:
            del self._pending[target.key]
            if self._declined is not None:
                self._declined(target.key)

    def _keep_yes(self, answer: str) -> None:
        """Keep a yes the agent's last read-back did not earn, for one retry.

        Only when the agent has spoken since the request was held: a yes given
        to nothing at all is never kept.
        """
        waiting = next(
            (p for p in reversed(self._pending.values()) if p.was_replied_to), None
        )
        if answer == "yes" and waiting is not None:
            waiting.keep_early_yes(self._provenance.epoch)

    def _hold(self, key: str, readback: str, substance: str) -> None:
        """Hold the request, newest last; a request already held for the same
        read-back keeps its evidence."""
        pending = self._pending.pop(key, None)
        if self._needs_new_readback(pending, readback):
            pending = _Pending(key, readback, substance)
        self._pending[key] = cast("_Pending", pending)
        while len(self._pending) > _PENDING:
            del self._pending[next(iter(self._pending))]

    @staticmethod
    def _needs_new_readback(pending: _Pending | None, readback: str) -> bool:
        """Return whether the request must be read back again.

        A revoked clearance counts: the person's old yes was to a conversation
        that has since taken in more untrusted text.
        """
        return pending is None or pending.readback != readback or pending.has_clearance
