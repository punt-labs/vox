"""Shared test fixtures for punt-vox."""

from __future__ import annotations

import importlib.abc
import importlib.machinery
import io
import logging
import os
import re
import shutil
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast, final
from unittest.mock import MagicMock, patch

import pytest
from _settings_daemon import InProcessSettingsDaemon
from pydub import AudioSegment

from punt_vox.core import dirs
from punt_vox.core.dirs import find_config_dir
from punt_vox.core.hook_log_context import HookLogContext
from punt_vox.core.types.health import HealthStatus
from punt_vox.daemon.providers.elevenlabs import ElevenLabsProvider
from punt_vox.daemon.providers.espeak import EspeakProvider, EspeakVoiceConfig
from punt_vox.daemon.providers.openai import OpenAIProvider
from punt_vox.daemon.providers.polly import PollyProvider, VoiceConfig
from punt_vox.daemon.providers.say import SayProvider, SayVoiceConfig
from punt_vox.daemon.record_store import RecordStore
from punt_vox.daemon.workers.branch_status import BranchStatus
from punt_vox.daemon.workers.contracts import HarnessProfile
from punt_vox.daemon.workers.unsaved_work import UnsavedWork

if TYPE_CHECKING:
    from starlette.websockets import WebSocket


@pytest.fixture(autouse=True)
def isolate_hook_log_context() -> Iterator[None]:
    """Keep a hook test's log prefix from reaching the next test."""
    factory = logging.getLogRecordFactory()
    yield
    logging.setLogRecordFactory(factory)
    HookLogContext.clear()


@pytest.fixture
def no_unsaved_work() -> Iterator[None]:
    """Answer the unsaved-work probes as clean, for tests whose git is faked.

    A test with a real repository never uses this: its probes run for real.
    """
    clean = UnsavedWork(0, False, "main")
    with (
        patch.object(BranchStatus, "unsaved", return_value=clean),
        patch.object(BranchStatus, "commits_ahead", return_value=(0, "main")),
    ):
        yield


@pytest.fixture
def recording_socket() -> tuple[WebSocket, list[dict[str, object]]]:
    """Capture JSON replies from a recording handler."""
    sent: list[dict[str, object]] = []

    @final
    class _WS:
        async def send_json(self, payload: dict[str, object]) -> None:
            sent.append(payload)

    return cast("WebSocket", _WS()), sent


@pytest.fixture
def harness_profile() -> MagicMock:
    """Mock a HarnessProfile with the integer input limit the protocol promises."""
    profile = MagicMock(spec=HarnessProfile)
    profile.input_limit = 1000
    return profile


@pytest.fixture
def recording_store(tmp_path: Path) -> RecordStore:
    """Provide an existing, isolated recording directory."""
    store = RecordStore(tmp_path / "recordings")
    store.root.mkdir(parents=True)
    return store


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Reject untracked quarantines before marker-based deselection."""
    for item in items:
        for mark in item.iter_markers("quarantine"):
            reason = mark.kwargs.get("reason")
            if not isinstance(reason, str) or not re.search(r"\bPL-\d+\b", reason):
                raise pytest.UsageError(
                    f"{item.nodeid}: quarantine requires reason= naming a Linear issue"
                )


# Test voice configs — constructed directly, no API call needed.
JOANNA = VoiceConfig(voice_id="Joanna", language_code="en-US", engine="neural")
HANS = VoiceConfig(voice_id="Hans", language_code="de-DE", engine="standard")
TATYANA = VoiceConfig(voice_id="Tatyana", language_code="ru-RU", engine="standard")
SEOYEON = VoiceConfig(voice_id="Seoyeon", language_code="ko-KR", engine="neural")


class PortAudioInitError(Exception):
    """Stands in for sounddevice's PortAudioError: an Exception, not OSError."""


@final
class _UninitializablePortAudio(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Import ``sounddevice`` as a host whose PortAudio loads but will not start.

    sounddevice initializes PortAudio while it is imported and raises its own
    PortAudioError when that fails, so the import itself raises it.
    """

    def find_spec(
        self,
        fullname: str,
        path: object,  # the import system's search path, unused here
        target: object = None,  # the import system's module, unused here
    ) -> importlib.machinery.ModuleSpec | None:  # None: not sounddevice
        del path, target
        if fullname != "sounddevice":
            return None
        return importlib.machinery.ModuleSpec(fullname, self)

    def exec_module(self, module: object) -> None:
        del module
        raise PortAudioInitError("Error querying host APIs [PaErrorCode -9999]")


@pytest.fixture
def uninitializable_portaudio(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make ``import sounddevice`` fail as PortAudio initialization does."""
    monkeypatch.delitem(sys.modules, "sounddevice", raising=False)
    monkeypatch.setattr(sys, "meta_path", [_UninitializablePortAudio(), *sys.meta_path])


@pytest.fixture
def tmp_output_dir(tmp_path: Path) -> Path:
    """Provide a temporary output directory."""
    out = tmp_path / "output"
    out.mkdir()
    return out


# ---------------------------------------------------------------------------
# Config hermeticity — belt-and-suspenders isolation from the real vox config
# ---------------------------------------------------------------------------
#
# ``DEFAULT_CONFIG_DIR`` is a *relative* path (``.punt-labs/vox``) and
# ``find_config_dir()`` walks up from the cwd.  Run from the repo root, both
# resolve to the developer's *real* ``.punt-labs/vox/``.  Any test that drives a
# config-writing path without redirecting the dir -- the ``vibe`` MCP tool, the
# ``/vibe`` CLI command -- would clobber the live config (: the session
# vibe "always reverts to sad" because test fixtures wrote into it).  The
# autouse fixture below makes every *ambient* config resolution land in a
# per-test tmp dir, so no test can read or write the real config through the
# default path.


@pytest.fixture(autouse=True)
def hermetic_home(  # pyright: ignore[reportUnusedFunction]
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Keep home-relative state and inherited subprocess HOME inside this test."""
    home = tmp_path_factory.mktemp("vox-home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PUNT_TELEMETRY", "off")
    return home


@pytest.fixture(autouse=True)
def hermetic_session_id(  # pyright: ignore[reportUnusedFunction]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keep the Claude Code session ID of whoever runs the suite out of every test.

    ``vox call`` reads it to continue that session, so a test run from inside a
    session would otherwise place session calls.
    """
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)


@pytest.fixture(autouse=True)
def hermetic_daemon_address(  # pyright: ignore[reportUnusedFunction]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keep the daemon named by the shell that runs the suite out of every test.

    A shell may point vox at a real daemon, on another computer through a tunnel.
    A test that means to name a daemon sets these itself. The tiers that use a
    real one start their own, and find it in the test's HOME or pass its address.
    """
    for name in ("VOXD_HOST", "VOXD_PORT", "VOXD_TOKEN"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def hermetic_config(  # pyright: ignore[reportUnusedFunction]
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Redirect every default vox-config resolution to a per-test tmp dir.

    Covers all three ways production code reaches the config with no explicit
    directory:

    * ``ConfigStore(None)`` and the module-level ``read_config`` /
      ``read_field`` / ``write_field`` / ``write_fields`` wrappers, which fall
      back to ``config.DEFAULT_CONFIG_DIR``;
    * callers that look ``find_config_dir`` / ``writable_config_dir`` up in
      ``dirs`` at call time;
    * the ``/vibe`` / ``notify`` / ``voice`` CLI commands, which read
      ``__main__.find_config_dir`` / ``__main__.writable_config_dir``.

    ``ConfigStore.hook_dir`` is redirected only for the checkout the suite runs
    from: a hook passes the ``cwd`` of its isolated payload directory, which
    resolves by the real walk.  Tests that exercise config-resolution walking
    (``test_dirs``, ``test_config``) call ``find_config_dir`` through their own
    module-level import, a binding captured before this patch, so their explicit
    ``start=`` behaviour is preserved.

    The redirect dir is minted from ``tmp_path_factory`` rather than the test's
    own ``tmp_path`` so it never appears when a test enumerates ``tmp_path`` or
    rebuilds ``tmp_path/.punt-labs/vox`` itself.
    """
    config_dir = tmp_path_factory.mktemp("vox-config") / ".punt-labs" / "vox"
    config_dir.mkdir(parents=True)

    # Seed a real ``provider:`` value so surfaces that fill from state through
    # SessionSpec get a configured provider by default. Without this every CLI
    # ``vox say``, hook synthesis, panel preview, and mic:unmute test would hit
    # the F1 refusal introduced by  and exit before the assertion it
    # was actually written for. Tests that mean to exercise F1 overwrite this
    # file explicitly; the seed keeps the rest of the suite unchanged.
    (config_dir / "vox.md").write_text("---\nprovider: elevenlabs\n---\n")

    def _resolve(_start: Path | None = None) -> Path:
        """Stand-in for ``find_config_dir`` that never escapes the tmp dir."""
        return config_dir

    walk = find_config_dir

    def _from(start: Path | None = None) -> Path | None:
        """Resolve hermetically from the checkout, by the real walk elsewhere."""
        here = (start or Path.cwd()).resolve()
        return dirs.find_config_dir(start) if here == _CHECKOUT else walk(start)

    monkeypatch.setattr("punt_vox.core.config.find_config_dir", _from)
    monkeypatch.setattr("punt_vox.core.config.DEFAULT_CONFIG_DIR", config_dir)
    monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", _resolve)
    monkeypatch.setattr("punt_vox.core.dirs.writable_config_dir", _resolve)
    return config_dir


@pytest.fixture
def outside_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Return a tmp dir the config walk cannot climb out of.

    pytest's ``tmp_path`` sits under this checkout's ``.tmp`` (and a TMPDIR may
    too), so the real walk from there finds the checkout's own config. Stopping
    the walk at ``tmp_path`` makes "no config above" true wherever the tests
    run, while still letting it climb through directories inside it.
    """
    root = tmp_path.resolve()

    def _bounded(start: Path | None) -> tuple[Path, ...]:
        path = (start or Path.cwd()).resolve()
        return tuple(p for p in (path, *path.parents) if p == root or root in p.parents)

    monkeypatch.setattr("punt_vox.core.dirs._ancestors", _bounded)
    return root


@pytest.fixture(autouse=True)
def hermetic_settings_daemon(monkeypatch: pytest.MonkeyPatch) -> None:  # pyright: ignore[reportUnusedFunction]
    """Answer the CLI's settings requests in this process, never from a real voxd.

    ``vox notify`` and ``vox speak`` ask the daemon to write the settings, and
    ``vox say`` and ``vox status`` to read them; the daemon's own code runs here,
    against the test's redirected config.
    """
    for module in ("client.settings_exchange", "cli.shell_settings"):
        monkeypatch.setattr(f"punt_vox.{module}.VoxClientSync", InProcessSettingsDaemon)


@pytest.fixture
def running_daemon() -> Iterator[None]:
    """Answer ``vox status``'s health check, so it goes on to ask for the settings."""
    with patch("punt_vox.cli.daemon.VoxClientSync") as client:
        client.return_value.health.return_value = HealthStatus.from_wire({})
        yield


@pytest.fixture
def conflicting_provider_environment(
    hermetic_config: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Configure ElevenLabs in the repo and conflicting legacy env defaults."""
    (hermetic_config / "vox.md").write_text(
        "---\nprovider: elevenlabs\nmodel: eleven_v3\nvoice: adam\n---\n"
    )
    monkeypatch.setenv("TTS_PROVIDER", "openai")
    monkeypatch.setenv("TTS_MODEL", "tts-1")


@pytest.fixture(autouse=True)
def hermetic_vibe_trace(  # pyright: ignore[reportUnusedFunction]
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Redirect the durable vibe-trace log into a per-test tmp dir.

    ``VibeTraceLog.default()`` resolves ``log_dir() / "vibe-trace.log"`` to the
    real ``~/.punt-labs/vox/logs/vibe-trace.log``.  Every test that drives
    ``music`` / ``VibeCommand.apply`` / the nudge hook builds a *default* sink,
    so without this each such test would append into that live proof trail --
    contaminating the exact record the subsystem exists to make trustworthy
    (the recurring test-config-pollution burn).  Patch the sink's bound
    ``log_dir`` so every default resolution lands under a tmp ``logs`` dir; no
    test can touch the real file.  The tmp dir keeps the ``logs`` basename so
    the default-path assertions still see the production layout.
    """
    logs = tmp_path_factory.mktemp("vibe-trace-state") / "logs"
    logs.mkdir(mode=0o700)  # the shared sink refuses a group-writable directory
    monkeypatch.setattr("punt_vox.core.vibe_trace.log_dir", lambda: logs)
    return logs


@pytest.fixture(autouse=True)
def hermetic_client_log(  # pyright: ignore[reportUnusedFunction]
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Redirect the unified ``vox.log`` into a per-test tmp ``logs`` dir.

    Every process appends its records to ``log_dir() / "vox.log"`` -- resolving to
    the real ``~/.punt-labs/vox/logs``. A CLI/hook test that configures logging and
    emits a record would otherwise write the developer's live log. The hermetic
    HOME redirects shared configuration; this redirects the timer and health.
    """
    logs = tmp_path_factory.mktemp("client-log-state") / "logs"
    logs.mkdir()
    monkeypatch.setattr("punt_vox.core.logging_config.log_dir", lambda: logs)
    return logs


# The machine's temp root, not ``TMPDIR``: on a dev box ``TMPDIR`` sits inside
# the checkout, whose ancestors are writable, which Lux refuses for a home.
# The directory the suite runs from, which holds this repo's real settings.
_CHECKOUT = Path(__file__).resolve().parent.parent

_SYSTEM_TEMP_ROOT = Path(os.sep) / "tmp"


def _repo_free_base() -> Path:
    """Return a temp base directory with no ``.punt-labs/vox`` ancestor.

    On dev boxes ``TMPDIR`` points at the repo's ``.tmp/`` (see .envrc),
    which sits inside a real ``.punt-labs/vox`` config.  ``find_config_dir``
    walks up into that ambient config, so tests asserting "no config
    resolves" break.  Climb above any config found from the platform temp
    root so the search starts clean — reproducing CI, where ``TMPDIR`` is
    outside the repo.
    """
    base = Path(tempfile.gettempdir()).resolve()
    while (found := find_config_dir(base)) is not None:
        # found is ``<repo>/.punt-labs/vox``; step above <repo>.
        base = found.parent.parent.parent
    if not os.access(base, os.W_OK):
        # A global ``~/.punt-labs/vox`` (present on a real dev box) forces the
        # climb all the way up to an unwritable root like ``/Users``. Fall back
        # to the system temp root, which is writable and has no vox-config
        # ancestor -- so ``mkdtemp`` succeeds and the search still resolves none.
        base = _SYSTEM_TEMP_ROOT.resolve()  # config-free writable base
    return base


@pytest.fixture
def enabled_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Run from a git repository where vox is enabled for the project.

    The enablement lookup walks up from the cwd to the nearest ``.git``. A test
    that runs from the real checkout, or from a ``tmp_path`` beneath it, reads
    the developer's own ``.punt-labs/local/vox/disabled`` marker. A repository
    of the test's own, with the project marker, makes the answer the same on
    every machine. A test that needs vox off removes the marker and says so.
    """
    repo = tmp_path / "enabled-repo"
    (repo / ".git").mkdir(parents=True)
    marker = repo / ".punt-labs" / "vox" / "enabled"
    marker.parent.mkdir(parents=True)
    marker.touch()
    monkeypatch.chdir(repo)
    return repo


@pytest.fixture
def lux_home(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Point ``HOME`` at a private directory Lux accepts as a claim home.

    Lux refuses to put its session claims under a home whose ancestors are
    writable by others, and a ``tmp_path`` beneath a developer's checkout often
    is. The system temp root is the one place that holds on every machine, so
    the home is minted there, never beside the checkout.
    """
    home = Path(
        tempfile.mkdtemp(prefix="vox-lux-home-", dir=_SYSTEM_TEMP_ROOT.resolve())
    )
    monkeypatch.setenv("HOME", str(home))
    try:
        yield home
    finally:
        shutil.rmtree(home, ignore_errors=True)


@pytest.fixture
def no_config_dir() -> Iterator[Path]:
    """Yield a temp dir guaranteed to have no ``.punt-labs/vox`` ancestor.

    ``tmp_path`` is unusable for config-resolution tests when ``TMPDIR``
    lives inside the repo, because the upward walk reaches the real
    config.  This fixture roots the tree above any such config and cleans
    it up afterward.
    """
    path = Path(tempfile.mkdtemp(dir=_repo_free_base()))
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def _generate_valid_mp3_bytes() -> bytes:
    """Generate minimal valid MP3 bytes using pydub."""
    silence = AudioSegment.silent(duration=50)
    buf = io.BytesIO()
    silence.export(buf, format="mp3")  # pyright: ignore[reportUnknownMemberType]
    return buf.getvalue()


# Cache to avoid regenerating on every call.
_VALID_MP3_BYTES: bytes | None = None


def _get_valid_mp3_bytes() -> bytes:
    global _VALID_MP3_BYTES
    if _VALID_MP3_BYTES is None:
        _VALID_MP3_BYTES = _generate_valid_mp3_bytes()  # pyright: ignore[reportConstantRedefinition]
    return _VALID_MP3_BYTES


def _make_polly_response() -> dict[str, Any]:
    """Create a mock Polly synthesize_speech response with valid MP3."""
    stream = MagicMock()
    stream.read.return_value = _get_valid_mp3_bytes()
    return {
        "AudioStream": stream,
        "ContentType": "audio/mpeg",
        "RequestCharacters": 10,
    }


@pytest.fixture
def mock_boto_client() -> MagicMock:
    """Create a mock boto3 Polly client that returns valid MP3 bytes."""
    client = MagicMock()
    client.synthesize_speech.side_effect = lambda **kwargs: _make_polly_response()  # pyright: ignore[reportUnknownLambdaType]
    return client


@pytest.fixture
def polly_provider(mock_boto_client: MagicMock) -> PollyProvider:
    """Create a PollyProvider with a mocked boto3 backend."""
    provider = PollyProvider(boto_client=mock_boto_client)
    # Pre-populate the VoiceResolver cache for tests.
    provider._voices._cache.update(  # pyright: ignore[reportPrivateUsage]
        {
            "joanna": JOANNA,
            "hans": HANS,
            "tatyana": TATYANA,
            "seoyeon": SEOYEON,
        }
    )
    provider._voices._loaded_at = 1.0  # pyright: ignore[reportPrivateUsage]
    return provider


def _make_openai_speech_response() -> MagicMock:
    """Create a mock OpenAI audio.speech.create() response with valid MP3."""
    response = MagicMock()
    response.content = _get_valid_mp3_bytes()
    return response


@pytest.fixture
def mock_openai_client() -> MagicMock:
    """Create a mock openai.OpenAI client that returns valid MP3 bytes."""
    client = MagicMock()
    client.audio.speech.create.side_effect = (
        lambda **kwargs: _make_openai_speech_response()  # pyright: ignore[reportUnknownLambdaType]
    )
    return client


@pytest.fixture
def openai_provider(mock_openai_client: MagicMock) -> OpenAIProvider:
    """Create an OpenAIProvider with a mocked OpenAI client."""
    return OpenAIProvider(client=mock_openai_client)


def _make_elevenlabs_stream_response() -> list[bytes]:
    """Create a mock ElevenLabs text_to_speech.stream() byte iterator."""
    return [_get_valid_mp3_bytes()]


@pytest.fixture
def mock_elevenlabs_client() -> MagicMock:
    """Create a mock ElevenLabs client that returns valid MP3 bytes."""
    client = MagicMock()
    client.text_to_speech.stream.side_effect = (
        lambda **kwargs: _make_elevenlabs_stream_response()  # pyright: ignore[reportUnknownLambdaType]
    )

    # Mock voices.get_all for voice resolution.
    voice_matilda = MagicMock()
    voice_matilda.name = "Matilda - Knowledgable, Professional"
    voice_matilda.voice_id = "XrExE9yKIg1WjnnlVkGX"

    voice_drew = MagicMock()
    voice_drew.name = "Drew - eloquent, calm"
    voice_drew.voice_id = "29vD33N1CtxCmqQRPOHJ"

    voices_response = MagicMock()
    voices_response.voices = [voice_matilda, voice_drew]
    client.voices.get_all.return_value = voices_response

    # Mock subscription for health checks.
    subscription = MagicMock()
    subscription.tier = "free"
    subscription.character_count = 500
    subscription.character_limit = 10000
    client.user.subscription.get.return_value = subscription

    return client


@pytest.fixture
def elevenlabs_provider(mock_elevenlabs_client: MagicMock) -> ElevenLabsProvider:
    """Create an ElevenLabsProvider with a mocked client."""
    return ElevenLabsProvider(client=mock_elevenlabs_client)


# ---------------------------------------------------------------------------
# macOS Say provider fixtures
# ---------------------------------------------------------------------------

FRED = SayVoiceConfig(name="Fred", locale="en_US")
SAMANTHA = SayVoiceConfig(name="Samantha", locale="en_US")
ANNA_SAY = SayVoiceConfig(name="Anna", locale="de_DE")


@pytest.fixture
def say_provider() -> SayProvider:
    """Create a SayProvider with platform and say command mocked."""
    with (
        patch("punt_vox.daemon.providers.say.platform") as mock_platform,
        patch("punt_vox.daemon.providers.say.shutil") as mock_shutil,
    ):
        mock_platform.system.return_value = "Darwin"
        mock_shutil.which.return_value = "/usr/bin/say"
        provider = SayProvider()

    # Pre-populate the VoiceResolver cache for tests.
    provider._voices._cache.update(  # pyright: ignore[reportPrivateUsage]
        {
            "fred": FRED,
            "samantha": SAMANTHA,
            "anna": ANNA_SAY,
        }
    )
    provider._voices._loaded_at = 1.0  # pyright: ignore[reportPrivateUsage]
    return provider


# ---------------------------------------------------------------------------
# espeak-ng provider fixtures
# ---------------------------------------------------------------------------

ENGLISH_ESPEAK = EspeakVoiceConfig(name="en", language="en")
GERMAN_ESPEAK = EspeakVoiceConfig(name="de", language="de")
FRENCH_ESPEAK = EspeakVoiceConfig(name="fr", language="fr")


@pytest.fixture
def espeak_provider() -> EspeakProvider:
    """Create an EspeakProvider with espeak-ng binary mocked."""
    with patch(
        "punt_vox.daemon.providers.espeak._find_espeak_binary",
        return_value="/usr/bin/espeak-ng",
    ):
        provider = EspeakProvider()

    # Pre-populate the VoiceResolver cache for tests.
    provider._voices._cache.update(  # pyright: ignore[reportPrivateUsage]
        {
            "english": ENGLISH_ESPEAK,
            "en": ENGLISH_ESPEAK,
            "german": GERMAN_ESPEAK,
            "de": GERMAN_ESPEAK,
            "french": FRENCH_ESPEAK,
            "fr": FRENCH_ESPEAK,
        }
    )
    provider._voices._loaded_at = 1.0  # pyright: ignore[reportPrivateUsage]
    return provider
