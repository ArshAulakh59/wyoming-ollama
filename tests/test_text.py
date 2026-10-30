"""Tests for splitting text into synthesis requests."""

from wyoming_ollama_tts.text import chunk_text, merge_pieces, split_sentences, wrap_long


def test_split_sentences_keeps_incomplete_remainder():
    sentences, remainder = split_sentences("Hallo Welt. Wie geht es? Ich bin noch")
    assert sentences == ["Hallo Welt.", "Wie geht es?"]
    assert remainder.strip() == "Ich bin noch"


def test_split_sentences_ignores_abbreviations():
    sentences, remainder = split_sentences("Das ist z. B. ein Test. Weiter")
    assert sentences == ["Das ist z. B. ein Test."]
    assert remainder.strip() == "Weiter"


def test_split_sentences_splits_on_newlines():
    sentences, remainder = split_sentences("Zeile eins\nZeile zwei")
    assert sentences == ["Zeile eins"]
    assert remainder == "Zeile zwei"


def test_split_sentences_handles_quotes_after_punctuation():
    sentences, _ = split_sentences('Er sagte "Hallo." Dann ging er.')
    assert sentences == ['Er sagte "Hallo."', "Dann ging er."]


def test_chunk_text_merges_short_sentences():
    assert chunk_text("Eins. Zwei. Drei.", 100) == ["Eins. Zwei. Drei."]


def test_chunk_text_respects_limit():
    chunks = chunk_text("Eins. Zwei. Drei.", 10)
    assert chunks == ["Eins.", "Zwei.", "Drei."]
    assert all(len(chunk) <= 10 for chunk in chunks)


def test_chunk_text_splits_overlong_sentence_on_word_boundaries():
    text = " ".join(["wort"] * 20)
    chunks = chunk_text(text, 24)
    assert all(len(chunk) <= 24 for chunk in chunks)
    assert " ".join(chunks) == text


def test_wrap_long_without_spaces():
    assert list(wrap_long("a" * 25, 10)) == ["a" * 10, "a" * 10, "a" * 5]


def test_merge_pieces_drops_empty_pieces():
    assert list(merge_pieces(["", "  ", "Hallo"], 100)) == ["Hallo"]


def test_chunk_text_of_empty_text():
    assert chunk_text("   ", 100) == []
