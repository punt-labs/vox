"""Probe the local ElevenLabs key without provisioning or dialing an agent."""

from __future__ import annotations

import os
from typing import cast

import httpx

from punt_vox.setup.doctor_result import OK, OPTIONAL, WARN, CheckResult

_SCOPE = "convai_write"
_PROBE_AGENT = "__vox_doctor_scope_probe__"
_PROBE_URL = "https://api.elevenlabs.io/v1/convai/conversation/get-signed-url"
_LABEL = f"ElevenLabs {_SCOPE} (local ELEVENLABS_API_KEY)"
_REQUEST_TIMEOUT_S = 5.0


def convai_key_check() -> CheckResult:
    """Check the shell key; voxd may have a separate service environment.

    A missing scope is told apart from an inconclusive API response.
    """
    key = os.environ.get("ELEVENLABS_API_KEY", "")
    if not key:
        return CheckResult.of(OPTIONAL, f"{_LABEL}: no key set", required=False)
    try:
        # The signed URL endpoint requires convai_write. No socket is
        # opened, so even an unexpected success cannot start a call.
        response = httpx.get(
            _PROBE_URL,
            headers={"xi-api-key": key},
            params={"agent_id": _PROBE_AGENT},
            timeout=_REQUEST_TIMEOUT_S,
        )
    except UnicodeError:
        return _warning("invalid key: contains non-ASCII characters")
    except (httpx.HTTPError, OSError) as exc:
        return _warning(f"could not verify scope ({type(exc).__name__})")
    return _status(response)


def _status(response: httpx.Response) -> CheckResult:
    detail = _error_detail(response)
    if response.status_code == 404 and _missing_agent(detail):
        return CheckResult.of(OK, f"{_LABEL}: granted", required=False)
    if response.status_code in (401, 403) and (reason := _denial(detail)):
        return _warning(reason)
    return _warning(f"could not verify scope (HTTP {response.status_code})")


def _denial(detail: dict[str, object]) -> str:
    """Return why the key was refused, or an empty string for an unknown reason."""
    status, message = detail.get("status"), detail.get("message")
    if status == "invalid_api_key":
        return "invalid key"
    if (
        status == "missing_permissions"
        and isinstance(message, str)
        and _SCOPE in message
    ):
        return "missing scope — enable ElevenAgents Write for the key"
    return ""


def _missing_agent(detail: dict[str, object]) -> bool:
    if detail.get("code") == "agent_not_found":
        return True
    message = detail.get("message")
    return (
        detail.get("status") == "document_not_found"
        and isinstance(message, str)
        and _PROBE_AGENT in message
    )


def _warning(message: str) -> CheckResult:
    return CheckResult.of(WARN, f"{_LABEL}: {message}", required=False)


def _error_detail(response: httpx.Response) -> dict[str, object]:
    try:
        payload: object = response.json()
    except (ValueError, RecursionError):
        return {}
    if not isinstance(payload, dict):
        return {}
    detail = cast("dict[str, object]", payload).get("detail")
    return cast("dict[str, object]", detail) if isinstance(detail, dict) else {}
