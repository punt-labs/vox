"""voxd package -- audio server daemon.

The package re-exports nothing: importing a light submodule such as the wire
value types under ``voxd.programs`` must not pull in the daemon, Starlette,
pydub or the provider SDKs. Callers import from the submodule that owns a name.
"""

from __future__ import annotations

__all__: list[str] = []
