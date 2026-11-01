"""Splitting text into synthesizable pieces."""

import re
from typing import Iterable, Iterator, List, Optional, Tuple

# A sentence ends at .!?… or a line break, optionally followed by quotes/brackets.
_SENTENCE_END = re.compile(r"(?<=[.!?…])[\"')\]”’]*(?=\s|$)|\n+")

# Don't treat these as sentence ends ("Dr. Who", "z. B.", "e.g.").
_ABBREVIATION = re.compile(
    r"(?:\b[A-Za-z]|\b(?:Dr|Mr|Mrs|Ms|St|Nr|bzw|ca|evtl|ggf|inkl|usw|vgl|z|u|o|d|Prof|Abb|Bd|Hr|Fr)\.)\s*$",
    re.IGNORECASE,
)


def split_sentences(text: str) -> Tuple[List[str], str]:
    """Split text into complete sentences plus an incomplete remainder.

    Used while streaming text in: everything that is certainly finished can be
    synthesized right away, the rest waits for more input.
    """
    sentences: List[str] = []
    start = 0

    for match in _SENTENCE_END.finditer(text):
        end = match.end()
        candidate = text[start:end]
        if not candidate.strip():
            start = end
            continue

        if match.group().strip() == "" or "\n" not in match.group():
            # Punctuation (not a line break): guard against abbreviations.
            if _ABBREVIATION.search(candidate.rstrip()[:-1] + " "):
                continue

        sentences.append(candidate.strip())
        start = end

    return sentences, text[start:]


def wrap_long(text: str, max_chars: int) -> Iterator[str]:
    """Yield pieces of at most max_chars, breaking on word boundaries."""
    text = text.strip()
    while len(text) > max_chars:
        window = text[:max_chars]
        split_at = max(window.rfind(" "), window.rfind("\n"))
        if split_at <= 0:
            split_at = max_chars

        piece = text[:split_at].strip()
        if piece:
            yield piece

        text = text[split_at:].strip()

    if text:
        yield text


def chunk_text(text: str, max_chars: int) -> List[str]:
    """Split text into synthesis requests of at most max_chars each.

    Sentences are kept intact where possible and merged back together while
    they fit, so prosody stays natural and the number of requests stays low.
    """
    sentences, remainder = split_sentences(text)
    if remainder.strip():
        sentences.append(remainder.strip())

    return list(merge_pieces(sentences, max_chars))


def merge_pieces(pieces: Iterable[str], max_chars: int) -> Iterator[str]:
    """Merge pieces up to max_chars, splitting any piece that is too long."""
    buffer: Optional[str] = None

    for piece in pieces:
        piece = piece.strip()
        if not piece:
            continue

        if len(piece) > max_chars:
            if buffer:
                yield buffer
                buffer = None

            yield from wrap_long(piece, max_chars)
            continue

        if buffer is None:
            buffer = piece
        elif len(buffer) + 1 + len(piece) <= max_chars:
            buffer = f"{buffer} {piece}"
        else:
            yield buffer
            buffer = piece

    if buffer:
        yield buffer
