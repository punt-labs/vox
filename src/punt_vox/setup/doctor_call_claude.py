"""Read the current Claude Code sign-in status without touching credentials."""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from typing import cast

from punt_vox.setup.doctor_result import OK, OPTIONAL, WARN, CheckResult

_LOGIN_WARNING = timedelta(days=10)
_AUTH_TIMEOUT_S = 5


def claude_login_check() -> CheckResult:
    """Ask Claude Code for auth status in the invoking shell's environment.

    The row is the end of the stored sign-in, not the OAuth refresh interval.
    """
    claude = shutil.which("claude")
    if claude is None:
        return CheckResult.of(
            OPTIONAL, "Claude login: Claude Code not found", required=False
        )
    try:
        result = subprocess.run(  # noqa: S603 - resolved executable, fixed argv
            [claude, "auth", "status", "--json"],
            capture_output=True,
            timeout=_AUTH_TIMEOUT_S,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return _unknown(f"timed out after {_AUTH_TIMEOUT_S}s")
    except OSError as exc:
        return _unknown(type(exc).__name__)
    try:
        payload = _auth_payload(result)
    except ValueError as exc:
        return _unknown(str(exc))
    return _status(payload, datetime.now(UTC))


def _auth_payload(result: subprocess.CompletedProcess[bytes]) -> dict[str, object]:
    """Return the JSON object ``claude auth status`` printed.

    A failed command is still read when it says the person is signed out.

    Raises:
        ValueError: The answer cannot be used; the text is the short reason.
    """
    failed = f"exit {result.returncode}" if result.returncode else ""
    try:
        payload: object = json.loads(result.stdout)
    except (ValueError, RecursionError):
        raise ValueError(failed or "invalid JSON") from None
    if not isinstance(payload, dict):
        raise ValueError("expected a JSON object")
    status = cast("dict[str, object]", payload)
    if failed and status.get("loggedIn") is not False:
        raise ValueError(failed)
    return status


def _status(payload: dict[str, object], now: datetime) -> CheckResult:
    value = payload.get("loginExpiresAt")
    if payload.get("loggedIn") is False:
        return _warning("not signed in — run 'claude auth login'")
    if payload.get("loggedIn") is not True:
        return _unknown("sign-in status not reported")
    if isinstance(value, str):
        try:
            expires = datetime.fromisoformat(value)
        except ValueError:
            return _unknown("invalid expiry date")
        if expires.utcoffset() is None:
            return _unknown("expiry date has no time zone")
        return _expiry(expires, now)
    if value is None:
        return CheckResult.of(
            OPTIONAL, "Claude login: active; expiry not reported", required=False
        )
    return _unknown("invalid expiry date")


def _expiry(expires: datetime, now: datetime) -> CheckResult:
    date = expires.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
    if expires <= now:
        return _warning(f"expired ({date}) — run 'claude auth login'")
    if expires - now <= _LOGIN_WARNING:
        return _warning(f"expires soon ({date}) — run 'claude auth login'")
    return CheckResult.of(OK, f"Claude login: expires {date}", required=False)


def _unknown(reason: str) -> CheckResult:
    return _warning(
        f"expiry could not be checked ({reason}) — run 'claude auth status'"
    )


def _warning(message: str) -> CheckResult:
    return CheckResult.of(WARN, f"Claude login: {message}", required=False)
