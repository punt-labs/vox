"""The one track of a ``music new`` album: made from the user's prompt, and recorded."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING, final

from punt_vox.daemon.programs.made_track import MadeTrack
from punt_vox.daemon.programs.part_tags import PartTags
from punt_vox.daemon.programs.producer import PartSpec
from punt_vox.daemon.programs.track_naming import TrackPrompt

if TYPE_CHECKING:
    from punt_vox.daemon.programs.producer import Producer
    from punt_vox.daemon.programs.store import PartStore

__all__ = ["AuthoredTrack"]


@final
@dataclass(frozen=True, slots=True)
class AuthoredTrack:
    """A verbatim prompt, and the name the user gave the album, empty for none.

    The track takes that name, else one from its prompt: the album's own name may be
    one the store made up from the date.
    """

    prompt: str
    given_name: str = ""

    async def make(self, producer: Producer, store: PartStore) -> None:
        """Have ``producer`` make the track into ``store``, and record it ready.

        Raises:
            ProducerBadInputError: If the prompt is refused.
            ProducerTransientError: If the provider fails for now.
            ProducerUnavailableError: If the provider can make no track.
            OSError: If the audio or the manifest cannot be written.
        """
        target = store.write_target(1)
        await producer.produce(PartSpec(self.prompt, 1, self._tags(store)), target)
        made = MadeTrack(1, target, self.prompt)
        store.record(await asyncio.to_thread(made.entry))

    def _tags(self, store: PartStore) -> PartTags:
        """Return the ID3 tags of the only track of the album in ``store``."""
        described = TrackPrompt(self.prompt)
        album = store.manifest().tags
        handle = album.name or album.slug()
        return PartTags(
            title=self.given_name or described.name or handle,
            album=handle,
            genre=album.style,
            index=1,
            total=1,
            bpm=described.bpm,
            key=described.id3_key,
        )
