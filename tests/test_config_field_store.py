"""ConfigStore satisfies the field view the worker policy depends on."""

from __future__ import annotations

from pathlib import Path

from punt_vox.core.config import ConfigStore
from punt_vox.core.types.config_field_store import ConfigFieldStore


def test_the_config_store_is_a_field_store(tmp_path: Path) -> None:
    store: ConfigFieldStore = ConfigStore(tmp_path / "vox.md")
    assert store.read_field("worker_allowlist") is None
