"""Run the vox command line, as the ``vox`` script and as ``python -m punt_vox``."""

from __future__ import annotations

from punt_vox.cli.app import app

__all__ = ["app"]

if __name__ == "__main__":
    app()
