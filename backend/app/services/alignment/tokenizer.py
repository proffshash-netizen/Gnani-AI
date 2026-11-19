"""
Transcript Tokenizer and Character Offset Tracker (Phase 4.9.5).

Guarantees:
- Reads original transcript verbatim.
- Emits tokens with exact character start and end offsets referring to original transcript text.
- Never modifies or normalizes original transcript characters in place.
- Provides phonetic/acoustic normalization for CTC aligner without mutating original tokens.
"""
from __future__ import annotations

import re
from typing import List
from pydantic import BaseModel, ConfigDict, Field


class RawToken(BaseModel):
    """A word token with exact character bounds referencing the authoritative transcript."""
    model_config = ConfigDict(frozen=True)

    token_index: int
    raw_text: str
    char_start: int
    char_end: int
    normalized_text: str


class TranscriptTokenizer:
    """
    Splits transcript into word tokens while preserving 100% immutable character offsets.
    """

    @classmethod
    def tokenize(cls, transcript: str) -> List[RawToken]:
        if not transcript or not transcript.strip():
            return []

        # Find all whitespace-separated word tokens
        matches = list(re.finditer(r"\S+", transcript))
        tokens: List[RawToken] = []

        for idx, m in enumerate(matches):
            raw_word = m.group(0)
            c_start = m.start()
            c_end = m.end()

            # Clean punctuation for CTC vocabulary matching while retaining alphanumeric + apostrophe
            cleaned = re.sub(r"[^A-Za-z0-9']", "", raw_word).upper()
            if not cleaned:
                # If the token was pure punctuation (e.g. "..."), normalized text is empty
                cleaned = raw_word.upper()

            tokens.append(
                RawToken(
                    token_index=idx,
                    raw_text=raw_word,
                    char_start=c_start,
                    char_end=c_end,
                    normalized_text=cleaned,
                )
            )

        return tokens
