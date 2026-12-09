from baobab.core.analysis_json import parse_analysis_json


def test_plain_json():
    assert parse_analysis_json('{"type": "analyse", "titre": "T"}') == {"type": "analyse", "titre": "T"}


def test_json_in_markdown_fence():
    raw = '```json\n{"type": "analyse", "titre": "Délai de l\'AGO"}\n```'
    assert parse_analysis_json(raw)["titre"] == "Délai de l'AGO"


def test_fence_without_language_and_surrounding_text():
    raw = 'Voici la fiche :\n```\n{"a": 1}\n```'
    assert parse_analysis_json(raw) == {"a": 1}


def test_text_before_and_after_json():
    assert parse_analysis_json('Analyse : {"a": {"b": 2}} Fin.') == {"a": {"b": 2}}


def test_truncated_json_inside_unclosed_fence():
    raw = '```json\n{"type": "analyse", "positions": [{"titre": "A"}, {"titre": "B"'
    fiche = parse_analysis_json(raw)
    assert fiche["type"] == "analyse"
    assert fiche["positions"][0]["titre"] == "A"


def test_empty_or_non_json():
    assert parse_analysis_json("") is None
    assert parse_analysis_json(None) is None
    assert parse_analysis_json("Erreur IA : TimeoutError") is None
    assert parse_analysis_json("[1, 2]") is None
