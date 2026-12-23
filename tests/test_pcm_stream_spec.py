"""``StreamSpec`` carries what a device needs to open one output stream."""

from __future__ import annotations

import dataclasses

from punt_vox.daemon.pcm_stream_spec import StreamSpec


def _spec() -> StreamSpec:
    return StreamSpec(
        samplerate=16_000,
        blocksize=320,
        callback=lambda _out, _frames, _time, _status: None,
        finished_callback=lambda: None,
    )


def test_a_spec_carries_its_four_fields() -> None:
    spec = _spec()
    assert (spec.samplerate, spec.blocksize) == (16_000, 320)
    assert callable(spec.callback)
    assert callable(spec.finished_callback)


def test_a_changed_spec_is_a_new_one_and_the_original_is_kept() -> None:
    spec = _spec()
    slower = dataclasses.replace(spec, samplerate=8_000)
    assert (spec.samplerate, slower.samplerate) == (16_000, 8_000)
    assert slower.callback is spec.callback
