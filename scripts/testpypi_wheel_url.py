"""Print the URL of the tagged punt-vox wheel on TestPyPI.

The release's ``test-install`` job installs this one file and resolves every
dependency from PyPI, because anyone can upload any name to TestPyPI. The
wheel must be the tagged version: a release with no wheel, or a wheel whose
file name names another version, stops the job with a message that says so.

Usage: python -I scripts/testpypi_wheel_url.py VERSION
"""

from __future__ import annotations

import http.client
import json
import sys
import urllib.parse
from typing import Final, Self, cast, final


@final
class WheelLookupError(ValueError):
    """TestPyPI's answer does not hold the tagged punt-vox wheel."""


@final
class ReleaseWheel:
    """The punt-vox wheel of one version on TestPyPI."""

    _PROJECT: Final = "punt-vox"
    _HOST: Final = "test.pypi.org"
    _version: str

    def __new__(cls, version: str) -> Self:
        self = super().__new__(cls)
        self._version = version
        return self

    @property
    def json_path(self) -> str:
        """TestPyPI's JSON API path for this version, the version quoted."""
        version = urllib.parse.quote(self._version, safe="")
        return f"/pypi/{self._PROJECT}/{version}/json"

    @property
    def json_url(self) -> str:
        """TestPyPI's JSON API address for this version."""
        return f"https://{self._HOST}{self.json_path}"

    def url_from(self, release: object) -> str:
        """Return the wheel URL from a parsed JSON API answer, or raise."""
        wheel = self._first_wheel(self._files(release))
        filename = str(wheel.get("filename", ""))
        # A wheel file name is <name>-<version>-<tags>.whl.
        parts = filename.split("-")
        found = parts[1] if len(parts) > 1 else "(none)"
        if found != self._version:
            msg = (
                f"TestPyPI's wheel for {self._PROJECT} {self._version} is "
                f"{filename!r}, which names version {found}"
            )
            raise WheelLookupError(msg)
        return self._https_url(wheel, filename)

    def _https_url(self, wheel: dict[str, object], filename: str) -> str:
        """Return the wheel entry's https URL, or raise when it has none."""
        url = wheel.get("url")
        if isinstance(url, str) and url.startswith("https://"):
            return url
        msg = f"TestPyPI's wheel {filename!r} has no https URL (url: {url!r})"
        raise WheelLookupError(msg)

    def _files(self, release: object) -> list[object]:
        """Return the answer's file list, or raise when it has none."""
        if isinstance(release, dict):
            files = cast("dict[str, object]", release).get("urls")
            if isinstance(files, list):
                return cast("list[object]", files)
        msg = (
            f"TestPyPI's answer for {self._PROJECT} {self._version} has no 'urls' list"
        )
        raise WheelLookupError(msg)

    def _first_wheel(self, files: list[object]) -> dict[str, object]:
        """Return the first wheel entry, or raise when there is none."""
        for entry in files:
            if isinstance(entry, dict):
                fields = cast("dict[str, object]", entry)
                if fields.get("packagetype") == "bdist_wheel":
                    return fields
        msg = f"TestPyPI has no wheel for {self._PROJECT} {self._version}"
        raise WheelLookupError(msg)

    def fetch(self) -> str:
        """Ask TestPyPI for this version and return its wheel URL, or raise.

        HTTPSConnection speaks only HTTPS to the one host, so no address in
        the answer or the argument can redirect the request elsewhere.
        """
        connection = http.client.HTTPSConnection(self._HOST, timeout=30)
        try:
            connection.request("GET", self.json_path)
            answer = connection.getresponse()
            body = answer.read()
        finally:
            connection.close()
        if answer.status != 200:
            msg = f"{self.json_url} answered HTTP {answer.status}"
            raise WheelLookupError(msg)
        return self.url_from(json.loads(body))

    @classmethod
    def main(cls, argv: list[str]) -> int:
        """Print the wheel URL; 1 on a lookup failure, 2 on a usage error."""
        if len(argv) != 1:
            print("usage: testpypi_wheel_url.py VERSION", file=sys.stderr)
            return 2
        try:
            print(cls(argv[0]).fetch())
        except (WheelLookupError, OSError, json.JSONDecodeError) as exc:
            print(f"testpypi_wheel_url: {exc}", file=sys.stderr)
            return 1
        return 0


if __name__ == "__main__":
    sys.exit(ReleaseWheel.main(sys.argv[1:]))
