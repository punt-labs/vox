"""``OutputStreamFactory`` is what opens a stream from one ``StreamSpec``."""

from __future__ import annotations

from punt_vox.daemon.pcm_silent import SilentOutputStream
from punt_vox.daemon.pcm_stream_factory import OutputStreamFactory
from punt_vox.daemon.pcm_stream_spec import StreamSpec


def test_the_silent_device_is_a_factory_and_opens_an_unstarted_stream() -> None:
    factory: OutputStreamFactory = SilentOutputStream
    finished: list[bool] = []
    factory(
        StreamSpec(
            samplerate=16_000,
            blocksize=320,
            callback=lambda _out, _frames, _time, _status: None,
            finished_callback=lambda: finished.append(True),
        )
    )
    # Nothing ran: an unstarted stream has not pulled a block or finished.
    assert finished == []
