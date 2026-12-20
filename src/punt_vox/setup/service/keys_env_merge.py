"""Decide which environment values ``vox daemon install`` writes to ``keys.env``."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.setup.service.key_admission import AwsCredentials, KeyAdmission
from punt_vox.setup.service.keys_env_report import KeyNotice, KeysEnvReport

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

_DIFFERS = "the environment's value differs (--rotate-keys replaces it)"
_AWS_DIFFERS = "the stored AWS key pair differs (--rotate-keys replaces it)"
_AWS_UNPAIRED = "the environment has no whole AWS key pair to rotate to"
_HEADER = (
    "# vox provider keys — loaded by voxd at startup\n"
    "# Written by: vox daemon install\n"
    "# Edit with your normal editor — no sudo required.\n\n"
)


@final
class KeysEnvMerge:
    """The stored keys with the environment's added, and a notice per skip.

    Each value is stripped first, as both readers strip it, then written only
    if :class:`KeyAdmission` admits it: an empty or refused value never
    removes a stored key.

    A credential that differs from the stored one replaces it only when
    *rotate* is set: a stale key exported by the installing shell must not
    silently replace a working one. Otherwise the stored value is kept and
    noted. A setting (profile, region, provider) still follows the shell. The
    AWS credentials are kept or replaced as one set (see :class:`AwsCredentials`).
    """

    __slots__ = (
        "_admission",
        "_aws",
        "_held",
        "_merged",
        "_notices",
        "_removed",
        "_rotated",
    )

    _admission: KeyAdmission
    _aws: AwsCredentials
    _held: dict[str, str]
    _merged: dict[str, str]
    _notices: list[KeyNotice]
    _removed: tuple[str, ...]
    _rotated: list[str]

    def __new__(
        cls,
        admission: KeyAdmission,
        stored: Mapping[str, str],
        env: Mapping[str, str],
        *,
        rotate: bool = False,
    ) -> Self:
        """Merge *env* onto *stored* under *admission*; *rotate* lets env replace."""
        self = super().__new__(cls)
        self._admission = admission
        self._merged = {key: value for key, value in stored.items() if value}
        self._notices = []
        self._rotated = []
        taken = admission.taken(env)
        self._aws = AwsCredentials(admission, self._merged, taken)
        self._held = self._held_over(taken, rotate=rotate)
        for key in sorted(taken):
            self._take(key, taken[key])
        self._removed = self._aws.stale(self._merged)
        self._drop(self._removed)
        return self

    @property
    def merged(self) -> Mapping[str, str]:
        """Return every key to write, stored and new alike; no value is empty."""
        return self._merged

    @property
    def notices(self) -> tuple[KeyNotice, ...]:
        """Return one notice per environment key that was not written."""
        return tuple(self._notices)

    @property
    def rotated(self) -> tuple[str, ...]:
        """Return the keys whose stored value an environment value replaced."""
        return tuple(self._rotated)

    @property
    def removed(self) -> tuple[str, ...]:
        """Return the stored AWS keys dropped with the key pair that replaced them."""
        return self._removed

    def text(self) -> str:
        """Return the keys.env content: the header, then sorted ``key=value`` lines."""
        body = "\n".join(f"{k}={v}" for k, v in sorted(self._merged.items()))
        return f"{_HEADER}{body}\n"

    def report(self, path: Path) -> KeysEnvReport:
        """Return the operator-facing account of this merge written to *path*."""
        return KeysEnvReport(
            path, tuple(self._notices), tuple(self._rotated), self._removed
        )

    def _take(self, key: str, value: str) -> None:
        """Write *value* for *key*, or note why not and leave the stored value."""
        reason = self._admission.refusal(key, value) or self._kept_over(key, value)
        if reason is None:
            self._merged[key] = value
        else:
            kept = key in self._merged
            aws_stay = not kept and self._aws.covers(key)
            self._notices.append(KeyNotice(key, reason, kept, aws_stay))

    def _held_over(self, taken: Mapping[str, str], *, rotate: bool) -> dict[str, str]:
        """Return the *taken* credentials kept off the file, each with why."""
        differing = {
            k for k, v in taken.items() if self._admission.replaces(self._merged, k, v)
        }
        if rotate:
            unpaired = self._aws.drift(differing) if self._aws.unpaired() else ()
            return dict.fromkeys(unpaired, _AWS_UNPAIRED)
        held = dict.fromkeys(self._aws.drift(differing), _AWS_DIFFERS)
        return held | dict.fromkeys(differing, _DIFFERS)

    def _kept_over(self, key: str, value: str) -> str | None:
        """Return why a differing stored credential stays; record it when rotated."""
        reason = self._held.get(key)
        if reason is None and self._admission.replaces(self._merged, key, value):
            self._rotated.append(key)
        return reason

    def _drop(self, keys: tuple[str, ...]) -> None:
        """Remove *keys* from the merged keys."""
        for key in keys:
            del self._merged[key]
