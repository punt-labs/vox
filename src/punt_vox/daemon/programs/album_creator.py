"""Turn a ``music on`` request into a bound album and a running creation."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.core.types.programs.vibe_label import VibeLabel
from punt_vox.daemon.programs.album_binder import AlbumBinder
from punt_vox.daemon.programs.album_tags import AlbumTags, PromptFingerprint, TagQuery
from punt_vox.daemon.programs.creation import AlbumRequest, AlbumTally, CreationStart

if TYPE_CHECKING:
    from punt_vox.core.types.programs.control import StartRequest
    from punt_vox.daemon.programs.album_id import AlbumId
    from punt_vox.daemon.programs.catalog import Catalog
    from punt_vox.daemon.programs.creation import Creations
    from punt_vox.daemon.programs.creation.unrecorded_track import UnrecordedTrack
    from punt_vox.daemon.programs.store import ProgramStore

__all__ = ["AlbumCreator"]

_DEFAULT_STYLE: Final = "ambient"
_NO_PROMPTS: Final = (
    "music needs prompts: pass base_prompt and 12 variations written for the style"
)


@final
class AlbumCreator:
    """Bind or mint the album a request names and start making its tracks.

    The creation side of the service: it writes into the catalog and the
    store and reads nothing that plays.
    """

    __slots__ = ("_binder", "_catalog", "_creations", "_store")
    _binder: AlbumBinder
    _catalog: Catalog
    _store: ProgramStore
    _creations: Creations

    def __new__(
        cls, catalog: Catalog, store: ProgramStore, creations: Creations
    ) -> Self:
        """Create an album creator over the shared catalog and store."""
        self = super().__new__(cls)
        self._binder = AlbumBinder(catalog, store)
        self._catalog = catalog
        self._store = store
        self._creations = creations
        return self

    def notify_changed(self) -> None:
        """Forget the creation bookkeeping of albums the catalog no longer has.

        A :class:`ChangeListener`: the catalog fires after every add and
        remove, so a removed album's unrecorded tracks go with it.
        """
        live = frozenset(album.locator for album in self._catalog.by_tags(TagQuery()))
        self._creations.forget_except(live)

    def create(self, request: StartRequest) -> CreationStart:
        """Bind or mint the album and start making its missing tracks.

        Returns the indices being made -- or why there are none -- at once:
        no track is waited for.
        Resolution is the catalog's: ``--name`` resumes the named album (or
        mints an auto-suffixed one), else the newest album matching the
        ``(style, vibe)`` tags and the prompt fingerprint resumes, and a
        mismatch mints a fresh album.

        Both checks run before the album is bound, so a refused request mints
        no album and holds no track.

        Raises:
            ValueError: If no prompts were given (vox writes no music prompt),
                or the daemon settings hold an invalid value.
            OSError: If the daemon settings file cannot be read.
        """
        prompts = request.prompts
        if prompts is None:
            raise ValueError(_NO_PROMPTS)
        self._creations.check_settings()
        clean_style, clean_vibe = self._tag_pair(request.style, request.vibe)
        fingerprint = PromptFingerprint.from_prompts(prompts.base, prompts.variations)
        album = self._binder.bind(
            AlbumTags(style=clean_style, vibe=clean_vibe, name=request.name),
            fingerprint,
        )
        store = self._store.open(album.locator)
        job = AlbumRequest(store=store, tags=album.manifest.tags, prompts=prompts)
        indices = self._creations.start(album.locator, job)
        if indices:
            return CreationStart.started(
                album.manifest.tags, indices, album_id=album.id.value
            )
        held = album.locator in self._creations.locators()
        lost = len(self._creations.unrecorded(album.locator))
        manifest = store.manifest()
        ready = len(manifest.ready_parts())
        return CreationStart.nothing_to_make(
            manifest.tags,
            AlbumTally(ready, len(manifest.failed_parts()), lost, held),
            album_id=album.id.value,
        )

    @staticmethod
    def _tag_pair(style: str | None, vibe: str | None) -> tuple[str, str]:
        """Return the ``(style, vibe)`` tags an album is stored under.

        A vibe with no usable text is stored as no vibe would be: the style
        stands in. A style with no usable text is stored as no style would be:
        the default stands in, so it can always stand in for the mood tag. The
        surfaces refuse such a style; this keeps a direct caller safe too.
        """
        usable = bool(VibeLabel(style or ""))
        clean_style = AlbumTags.canonical(style or "") if usable else _DEFAULT_STYLE
        clean_vibe = VibeLabel(vibe or "").value or VibeLabel(clean_style).value
        return clean_style, clean_vibe

    async def cancel(self, album_id: AlbumId) -> None:
        """Stop making the album's tracks; return once nothing writes them."""
        await self._creations.cancel(album_id)

    def locators(self) -> frozenset[str]:
        """Return the albums a creation is writing into right now."""
        return self._creations.locators()

    def held(self, locator: str) -> int:
        """Return how many of the album's tracks creations are making now."""
        return self._creations.held(locator)

    def unmade(self, locator: str) -> dict[int, str]:
        """Return the tracks an outage left unmade, with the last reason each."""
        return self._creations.unmade(locator)

    def unrecorded(self, locator: str) -> tuple[UnrecordedTrack, ...]:
        """Return the album's tracks whose outcome could not be written."""
        return self._creations.unrecorded(locator)

    def shutdown(self) -> None:
        """Cancel every running creation: the daemon is stopping."""
        self._creations.shutdown()
