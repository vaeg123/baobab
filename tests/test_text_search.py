import re

from baobab.core.text_search import accent_regex, keywords, norm_text, query_terms, stems


def test_norm_text_removes_accents_case_and_line_breaks():
    assert norm_text("L’Assemblée\nGÉNÉRALE   ordinaire") == "l'assemblee generale ordinaire"


def test_keywords_drop_stopwords_and_short_words():
    words = keywords("Quel est le délai pour tenir l'assemblée générale et que risque le gérant ?")
    assert words == ["delai", "tenir", "assemblee", "generale", "gerant"]


def test_stems_cover_word_variants():
    assert "convoqu" in stems("convoque") and "convoqu" in stems("convoquer")
    assert stems("assemblées") == ["assembl"]


def test_accent_regex_matches_unaccented_ocr_text_and_neutralises_specials():
    pattern = accent_regex("L’assemblée générale")
    for text in ["L' assemblee\ngenerale", "l’Assemblée Générale", "L'ASSEMBLEE GENERALE"]:
        assert re.search(pattern, text, re.I), text
    assert accent_regex("a.b(") == r"[aàáâãäåAÀÁÂÃÄÅ]\.b\("


def test_query_terms_keep_accents_for_full_text():
    assert query_terms("Le gérant de la SARL") == ["gérant", "sarl"]
