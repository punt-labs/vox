"""Credentialed provider matrix, strict in the nightly workflow."""

from __future__ import annotations

import logging
import os
from pathlib import Path

import pytest

from punt_vox.core.types.provider_protocols import TTSProvider
from punt_vox.daemon.providers.elevenlabs import ElevenLabsProvider
from punt_vox.daemon.providers.openai import OpenAIProvider
from punt_vox.daemon.providers.polly import PollyProvider
from punt_vox.daemon.speech.normalize import normalize_for_speech
from roundtrip.backends import transcriber
from roundtrip.oracle import assert_transcript, decode, synthesize, words
from roundtrip.test_offline import CORPUS

logger = logging.getLogger(__name__)

pytestmark = [pytest.mark.roundtrip, pytest.mark.integration]

# Every provider/backend/passage case usually measures WER 0.000, but Scribe
# has heard "results" for "result" in the 15-word identifiers passage (WER
# .067). One misheard word is transcription noise; two are a regression.
# Long passages keep the 5% limit.
LIVE_THRESHOLD = 0.05


def live_limit(reference: str) -> float:
    """Return the WER limit for ``reference``: one wrong word, or 5% if larger."""
    return max(LIVE_THRESHOLD, 1 / len(words(reference)))


def require_credentials(provider: str, backend: str) -> None:
    required = {
        "elevenlabs": ["ELEVENLABS_API_KEY"],
        "openai": ["OPENAI_API_KEY"],
        "polly": ["AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_DEFAULT_REGION"],
    }[provider]
    if backend == "scribe":
        required = [*required, "ELEVENLABS_API_KEY"]
    missing = sorted({name for name in required if not os.environ.get(name)})
    if missing:
        reason = "roundtrip prerequisite missing: " + ", ".join(missing)
        if os.environ.get("VOX_ROUNDTRIP_REQUIRE_LIVE") == "1":
            pytest.fail(reason)
        pytest.skip(reason)


@pytest.mark.parametrize("provider", ["elevenlabs", "openai", "polly"])
@pytest.mark.parametrize("backend", ["scribe", "whisper"])
@pytest.mark.parametrize(
    "text", CORPUS, ids=["garden", "river", "identifiers", "chunks"]
)
async def test_live_roundtrip(
    provider: str, backend: str, text: str, tmp_path: Path
) -> None:
    require_credentials(provider, backend)
    factory: dict[str, type[TTSProvider]] = {
        "elevenlabs": ElevenLabsProvider,
        "openai": OpenAIProvider,
        "polly": PollyProvider,
    }
    path = synthesize(factory[provider](), text, tmp_path)
    decode(path)
    actual = await transcriber(backend)(path)
    reference = normalize_for_speech(text)
    error = assert_transcript(reference, actual, live_limit(reference))
    logger.info("%s/%s WER=%.3f: %s", provider, backend, error, text[:45])
