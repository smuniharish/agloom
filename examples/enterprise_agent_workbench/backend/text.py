"""Tokenization shared by the lexical knowledge and policy searches."""

from __future__ import annotations

import re

WORDS = re.compile(r"[a-z0-9]+")
STOP_WORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "can",
        "do",
        "for",
        "how",
        "i",
        "in",
        "is",
        "my",
        "of",
        "on",
        "or",
        "the",
        "to",
        "what",
        "when",
        "where",
    }
)


def terms(text: str, stop_words: frozenset[str] = STOP_WORDS) -> set[str]:
    return set(WORDS.findall(text.casefold())) - stop_words
