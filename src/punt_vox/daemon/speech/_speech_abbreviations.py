"""Whole-word expansions for spoken developer text."""

from __future__ import annotations

from typing import ClassVar, Self, final


@final
class SpeechAbbreviations:
    """One word, looked up among programmer and conversational abbreviations."""

    _WORDS: ClassVar[dict[str, str]] = {
        # Programmer terms
        "stderr": "standard error",
        "stdout": "standard output",
        "stdin": "standard input",
        "eof": "E O F",
        "env": "environment",
        "dir": "directory",
        "config": "configuration",
        "args": "arguments",
        "params": "parameters",
        "auth": "authentication",
        "repo": "repository",
        "src": "source",
        "tmp": "temporary",
        "deps": "dependencies",
        "impl": "implementation",
        "init": "initialize",
        "ctx": "context",
        # Internet slang
        "lol": "laughing out loud",
        "rofl": "rolling on the floor laughing",
        "lmao": "laughing my ass off",
        "lmfao": "laughing my head off",
        "smh": "shaking my head",
        "tbh": "to be honest",
        "imo": "in my opinion",
        "imho": "in my humble opinion",
        "fwiw": "for what it's worth",
        "afaik": "as far as I know",
        "brb": "be right back",
        "ttyl": "talk to you later",
        "ftw": "for the win",
        "omg": "oh my god",
        "wtf": "what the heck",
    }

    __slots__ = ("_key",)
    _key: str

    def __new__(cls, word: str) -> Self:
        """Hold *word* by its case-folded lookup key."""
        self = super().__new__(cls)
        self._key = word.lower()
        return self

    def expansion(self) -> str | None:
        """Return the whole-word expansion; None when the word has none."""
        return SpeechAbbreviations._WORDS.get(self._key)
