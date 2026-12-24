"""A real voxd speaks from the choice it holds when a request names none.

The daemon is the one ``test_voice_selection_subprocess`` runs: an empty home and
a PATH holding one fake ``espeak-ng``. This fake also writes each speaking
invocation's voice to a file, so the test reads which voice the daemon chose.
"""

from __future__ import annotations

import json
import shutil
import stat
import sys
from pathlib import Path

import pytest
from test_voice_selection_subprocess import espeak_env, running_voxd

from punt_vox.core.client_errors import VoxdRejectionError
from punt_vox.core.types.synthesis import SynthesisSpec
from punt_vox.core.types.voice_request import SelectionRequest
from punt_vox.core.types.voice_selection import SelectionResult, VoiceTriple

pytestmark = pytest.mark.subprocess

_VOICES = (
    "Pty Language Age/Gender VoiceName          File        Other Languages\n"
    " 5  en            --/M      English                gmw/en      (en 2)\n"
    " 5  de            --/M      German                 gmw/de      (de 2)\n"
)


def _recording_env(tmp_path: Path) -> tuple[dict[str, str], Path]:
    """Return a daemon env whose espeak-ng logs the ``-v`` voice of each speech."""
    env = espeak_env(tmp_path)
    log = tmp_path / "spoken.log"
    binary = shutil.which("espeak-ng", path=env["PATH"])
    assert binary is not None
    script = Path(binary)
    script.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "args = sys.argv[1:]\n"
        "if '--voices' in args:\n"
        f"    sys.stdout.write({_VOICES!r})\n"
        "else:\n"
        f"    open({str(log)!r}, 'a').write(args[args.index('-v') + 1] + '\\n')\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return env, log


def _spoken(log: Path) -> list[str]:
    return log.read_text().splitlines() if log.exists() else []


def test_one_shot_voice_can_replace_a_withdrawn_voice_for_one_request(
    tmp_path: Path,
) -> None:
    env, log = _recording_env(tmp_path)
    store = Path(env["HOME"]) / ".punt-labs/vox/voice-selection.json"
    store.parent.mkdir(parents=True)
    saved = VoiceTriple("espeak", "", "withdrawn")
    store.write_text(json.dumps({"default": saved.to_record(), "repos": []}))
    before = store.read_bytes()
    with running_voxd(env) as vox:
        result = vox.synthesize("one shot", SynthesisSpec(voice="de"))
        assert (result.provider, result.voice) == ("espeak", "de")
        with pytest.raises(VoxdRejectionError, match="withdrawn"):
            vox.synthesize("still unavailable")
        assert vox.select_voice(SelectionRequest()).triple == saved
    assert _spoken(log) == ["de"]
    assert store.read_bytes() == before


def test_daemon_recovers_exact_voice_only_on_new_speech(tmp_path: Path) -> None:
    """Use the real readiness check with a removable, silent local provider."""
    env, log = _recording_env(tmp_path)
    binary = Path(env["PATH"]) / "espeak-ng"
    request = SelectionRequest(repo="/work/a")
    spec = SynthesisSpec(repo=request.root)
    with running_voxd(env) as vox:
        saved = vox.select_voice(SelectionRequest(repo=request.root, voice="de"))
        assert saved.triple == VoiceTriple("espeak", "", "de")
        hidden = binary.rename(tmp_path / "offline")
        assert vox.select_voice(request).result is SelectionResult.no_credentials
        with pytest.raises(VoxdRejectionError, match="espeak"):
            vox.synthesize("unavailable", spec)
    with running_voxd(env) as vox:
        assert vox.select_voice(request).triple == saved.triple
        hidden.rename(binary)
        assert vox.select_voice(request) == saved
        assert _spoken(log) == []
        vox.synthesize("new request", spec)
    assert _spoken(log) == ["de"]


def test_missing_credentials_do_not_route_text_to_the_available_provider(
    tmp_path: Path,
) -> None:
    env, log = _recording_env(tmp_path)
    store = Path(env["HOME"]) / ".punt-labs/vox/voice-selection.json"
    store.parent.mkdir(parents=True)
    saved = VoiceTriple("elevenlabs", "eleven_v3", "matilda").to_record()
    store.write_text(json.dumps({"default": saved, "repos": []}))
    before = store.read_bytes()
    with running_voxd(env) as vox:
        with pytest.raises(VoxdRejectionError, match="elevenlabs"):
            vox.synthesize("private sentence", SynthesisSpec(repo="/work/a"))
        assert _spoken(log) == []
        vox.synthesize("authorized sentence", SynthesisSpec(provider="espeak"))
        assert _spoken(log) == ["en"]
        assert store.read_bytes() == before


def test_speech_with_no_voice_uses_the_voice_held_for_its_repo(tmp_path: Path) -> None:
    """The repo's held voice speaks when the request names no provider or voice."""
    env, log = _recording_env(tmp_path)
    with running_voxd(env) as vox:
        vox.select_voice(SelectionRequest(repo="/work/a", voice="en"))
        held = vox.select_voice(SelectionRequest(repo="/work/a")).triple
        vox.synthesize("hello", SynthesisSpec(repo="/work/a"))
        assert held == VoiceTriple("espeak", "", "en")
    assert _spoken(log) == ["en"]


def test_speech_with_no_provider_at_all_speaks_the_default_without_fault(
    tmp_path: Path,
) -> None:
    """A request naming no provider, voice or repo is answered, not refused."""
    env, log = _recording_env(tmp_path)
    with running_voxd(env) as vox:
        result = vox.synthesize("hello")
        assert result.request_id
    assert len(_spoken(log)) == 1


def test_an_explicit_voice_wins_and_leaves_the_held_choice_unchanged(
    tmp_path: Path,
) -> None:
    """A request naming a voice speaks it for that request only."""
    env, log = _recording_env(tmp_path)
    with running_voxd(env) as vox:
        vox.select_voice(SelectionRequest(repo="/work/a", voice="en"))
        vox.synthesize("hello", SynthesisSpec(repo="/work/a", voice="de"))
        after = vox.select_voice(SelectionRequest(repo="/work/a")).triple
        assert after == VoiceTriple("espeak", "", "en")
    assert _spoken(log) == ["de"]


def test_a_repo_with_no_choice_speaks_with_the_machine_default(tmp_path: Path) -> None:
    """Another repo's choice does not leak: a repo with none speaks the default.

    The machine default is the provider's own default voice (``en``), not the
    first voice espeak lists (``de``).
    """
    env, log = _recording_env(tmp_path)
    with running_voxd(env) as vox:
        vox.select_voice(SelectionRequest(repo="/work/a", voice="de"))
        vox.synthesize("hello", SynthesisSpec(repo="/work/b"))
        default = vox.select_voice(SelectionRequest()).triple
        assert default == VoiceTriple("espeak", "", "en")
    assert _spoken(log) == ["en"]


def test_the_reply_names_the_provider_and_voice_that_spoke(tmp_path: Path) -> None:
    """The client sent neither, so the reply is the only place that says what spoke."""
    env, _log = _recording_env(tmp_path)
    with running_voxd(env) as vox:
        vox.select_voice(SelectionRequest(repo="/work/a", voice="en"))
        result = vox.synthesize("hello", SynthesisSpec(repo="/work/a"))
    assert (result.provider, result.voice) == ("espeak", "en")


def test_the_reply_to_a_request_naming_a_voice_names_that_voice(
    tmp_path: Path,
) -> None:
    env, _log = _recording_env(tmp_path)
    with running_voxd(env) as vox:
        vox.select_voice(SelectionRequest(repo="/work/a", voice="en"))
        result = vox.synthesize("hello", SynthesisSpec(repo="/work/a", voice="de"))
    assert (result.provider, result.voice) == ("espeak", "de")
