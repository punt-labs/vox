"""BindAddress names where voxd's socket binds."""

from __future__ import annotations

from punt_vox.daemon.config import BindAddress


def test_the_label_names_host_and_port() -> None:
    assert BindAddress("127.0.0.1", 8421).label() == "127.0.0.1:8421"


def test_the_address_is_a_value() -> None:
    assert BindAddress("::1", 0) == BindAddress("::1", 0)
