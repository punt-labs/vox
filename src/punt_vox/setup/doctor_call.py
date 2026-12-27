"""Advisory diagnostics for the voice call on the local host."""

from __future__ import annotations

from punt_vox.setup.doctor_call_claude import claude_login_check
from punt_vox.setup.doctor_call_cleanup import worker_cleanup_check
from punt_vox.setup.doctor_call_daemon import mic_capture_check, worker_repos_check
from punt_vox.setup.doctor_call_scope import convai_key_check
from punt_vox.setup.doctor_call_workers import call_worker_checks
from punt_vox.setup.doctor_result import OPTIONAL, CheckResult


def call_checks() -> list[CheckResult]:
    """Report the credential, launcher, daemon-side mic and allowlist rows.

    No call is started. The echo cancellation row is advice, not a probe.
    """
    return [
        convai_key_check(),
        claude_login_check(),
        *call_worker_checks(),
        mic_capture_check(),
        worker_repos_check(),
        worker_cleanup_check(),
        CheckResult.of(
            OPTIONAL,
            "Echo cancellation: not built in; use 'vox call --headset'"
            " or declare an already configured system AEC path with --aec",
            required=False,
        ),
    ]
