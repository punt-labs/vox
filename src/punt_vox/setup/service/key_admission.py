"""Decide whether ``vox daemon install`` may write environment values."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Self, final

from punt_vox.setup.service.key_value_policy import ValuePolicy

_HEADER_POLICY = ValuePolicy.header_safe()
_SETTING_POLICY = ValuePolicy.printable()
_EMPTY = "empty in the environment"
# Names whose values sign requests but never go on the wire.
_SIGN_ONLY = frozenset({"AWS_SECRET_ACCESS_KEY"})
_AWS_PAIR = frozenset({"AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"})
AWS_SIGNING_KEYS = frozenset(
    {"AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"}
)


@final
class KeyAdmission:
    """Whether a stripped environment value may go into ``keys.env``, and why not.

    Built from the names ``keys.env`` may hold and the subset whose values travel
    as HTTP header content; the caller owns both sets, so these rules carry no
    provider knowledge of their own.

    An empty value is never written, so a failed secret lookup exporting
    ``KEY=""`` cannot wipe a working credential; nor is a value its
    :class:`ValuePolicy` refuses, which stops any line break smuggling extra
    ``key=value`` lines into the file. Header-carried values must be printable
    non-space ASCII, which also rejects a pasted smart quote. The AWS secret key
    only signs and never goes on the wire. The region does reach the wire, as
    part of the endpoint host name, but botocore validates it against its own
    host-label pattern before building a request, so it, the secret key, and
    the plain settings (profile, provider) need only stay on their own line.
    """

    __slots__ = ("_policies",)

    # One entry per name keys.env may hold: header-carried names map to the
    # header-safe policy, the rest to the printable one.
    _policies: dict[str, ValuePolicy]

    def __new__(cls, names: frozenset[str], header_carried: frozenset[str]) -> Self:
        """Admit values for *names*; those in *header_carried* go on the wire."""
        if not header_carried <= names:
            stray = sorted(header_carried - names)
            msg = f"header-carried names outside the key names: {stray}"
            raise ValueError(msg)
        self = super().__new__(cls)
        self._policies = {
            key: _HEADER_POLICY if key in header_carried else _SETTING_POLICY
            for key in names
        }
        return self

    def taken(self, env: Mapping[str, str]) -> dict[str, str]:
        """Return the stripped *env* values of the names ``keys.env`` may hold."""
        return {key: env[key].strip() for key in self._policies.keys() & env.keys()}

    def refusal(self, key: str, value: str) -> str | None:
        """Return why *value* is not written for *key*; ``None`` means write it."""
        if not value:
            return _EMPTY
        refusal = self._policies.get(key, _SETTING_POLICY).refusal(value)
        return None if refusal is None else f"refused: {refusal}"

    def replaces(self, stored: Mapping[str, str], key: str, value: str) -> bool:
        """Return whether writable *value* would replace a *stored* credential.

        A credential is a header-carried value or the AWS secret key, which signs
        but never goes on the wire.
        """
        credential = self._policies.get(key) is _HEADER_POLICY or key in _SIGN_ONLY
        return (
            credential
            and stored.get(key, value) != value
            and self.refusal(key, value) is None
        )


@final
class AwsCredentials:
    """The stored and shell AWS key id, secret and session token of one merge.

    AWS signs with all three together, so a merge keeps or replaces them as
    one set: a kept pair never takes the shell's session token, a pair the
    shell replaces never keeps the stored token beside it, and rotation needs
    a whole new pair from the shell.
    """

    __slots__ = ("_admission", "_stored", "_taken")

    _admission: KeyAdmission
    _stored: dict[str, str]
    _taken: dict[str, str]

    def __new__(
        cls,
        admission: KeyAdmission,
        stored: Mapping[str, str],
        taken: Mapping[str, str],
    ) -> Self:
        """Create the AWS credentials of a merge of *taken* onto *stored*."""
        self = super().__new__(cls)
        self._admission = admission
        self._stored = {k: v for k, v in stored.items() if k in AWS_SIGNING_KEYS}
        self._taken = {k: v for k, v in taken.items() if k in AWS_SIGNING_KEYS}
        return self

    def covers(self, key: str) -> bool:
        """Return whether *key* belongs to a stored AWS credential set."""
        return key in AWS_SIGNING_KEYS and bool(self._stored)

    def drift(self, differing: set[str]) -> set[str]:
        """Return the shell's AWS values not stored, once any of *differing* is."""
        if not differing & AWS_SIGNING_KEYS:
            return set()
        return {k for k, v in self._taken.items() if self._stored.get(k) != v}

    def unpaired(self) -> bool:
        """Return whether a stored set has no whole writable shell pair."""
        return bool(self._stored) and any(
            self._admission.refusal(k, self._taken.get(k, "")) for k in _AWS_PAIR
        )

    def stale(self, merged: Mapping[str, str]) -> tuple[str, ...]:
        """Return the stored AWS keys left behind once *merged* replaced the pair."""
        written = {k for k, v in self._taken.items() if merged.get(k) == v}
        if self._pair_kept(merged, written):
            return ()
        return tuple(sorted(self._stored.keys() - written))

    def _pair_kept(self, merged: Mapping[str, str], written: set[str]) -> bool:
        """Return whether *merged* keeps the stored pair, or writes no whole one."""
        stored_pair = self._stored.keys() & _AWS_PAIR
        if not stored_pair:
            return not written >= _AWS_PAIR
        return all(self._stored[k] == merged.get(k) for k in stored_pair)
