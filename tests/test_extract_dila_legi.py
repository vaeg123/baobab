"""Extraction des articles de codes depuis une archive LEGI de la DILA."""

import gzip
import io
import json
import sys
import tarfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import extract_dila_legi as legi  # noqa: E402

ARTICLE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<ARTICLE>
<META><META_COMMUN><ID>LEGIARTI000035644154</ID><ORIGINE>LEGI</ORIGINE><NATURE>Article</NATURE></META_COMMUN>
<META_SPEC><META_ARTICLE><NUM>L1234-9</NUM><ETAT>VIGUEUR</ETAT><DATE_DEBUT>2017-09-24</DATE_DEBUT><DATE_FIN>2999-01-01</DATE_FIN></META_ARTICLE></META_SPEC></META>
<CONTEXTE><TEXTE cid="LEGITEXT000006072050"><TITRE_TXT>Code du travail</TITRE_TXT>
<TM><TITRE_TM id="a">Partie législative</TITRE_TM><TM><TITRE_TM id="b">Première partie : Les relations individuelles de travail</TITRE_TM></TM></TM></TEXTE></CONTEXTE>
<NOTA><CONTENU/></NOTA>
<LIENS><LIEN cidtexte="JORFTEXT000035607388" datesignatexte="2017-09-22" sens="cible" typelien="MODIFIE">Ordonnance n°2017-1387 du 22 septembre 2017 - art. 39</LIEN>
<LIEN cidtexte="LEGITEXT000006072050" datesignatexte="2999-01-01" sens="source" typelien="CITATION">Code du travail - art. L1234-14</LIEN>
<LIEN cidtexte="JORFTEXT000000886460" datesignatexte="1984-01-11" sens="cible" typelien="CITATION">Loi n° 84-16 du 11 janvier 1984 - art. 41 (VT)</LIEN></LIENS>
<BLOC_TEXTUEL><CONTENU><p>Le salarié titulaire d'un contrat de travail à durée indéterminée,<br/> licencié alors qu'il compte 8 mois d'ancienneté&#160;…</p></CONTENU></BLOC_TEXTUEL>
</ARTICLE>""".encode("utf-8")


def test_parse_article_keeps_dates_status_and_section():
    row = legi.parse_article(ARTICLE_XML, "travail", "Freemium_legi_global.tar.gz")
    assert row["legiarti_id"] == "LEGIARTI000035644154"
    assert row["num"] == "L1234-9" and row["status"] == "VIGUEUR"
    assert row["valid_from"] == "2017-09-24" and row["valid_until"] is None
    assert row["section_path"] == "Partie législative > Première partie : Les relations individuelles de travail"
    assert row["content"].startswith("Le salarié titulaire d'un contrat de travail à durée indéterminée, licencié")
    assert row["nota"] is None and len(row["content_sha256"]) == 64
    assert row["modified_by"] == [{"type": "modifie", "text_id": "JORFTEXT000035607388",
                                   "title": "Ordonnance n°2017-1387 du 22 septembre 2017 - art. 39", "date": "2017-09-22"}]


def test_extract_streams_only_the_requested_codes(tmp_path):
    archive = tmp_path / "legi.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        for name, data in [
            ("legi/global/code_et_TNC_en_vigueur/code_en_vigueur/LEGI/TEXT/00/00/06/07/20/LEGITEXT000006072050/article/LEGI/ARTI/00/00/35/64/41/LEGIARTI000035644154.xml", ARTICLE_XML),
            ("legi/global/code_et_TNC_en_vigueur/code_en_vigueur/LEGI/TEXT/00/00/06/07/07/LEGITEXT000006070721/article/LEGI/ARTI/00/00/06/41/LEGIARTI000006419280.xml", ARTICLE_XML),
            ("legi/global/code_et_TNC_en_vigueur/code_en_vigueur/LEGI/TEXT/00/00/06/07/20/LEGITEXT000006072050/texte/struct/LEGITEXT000006072050.xml", b"<TEXTELR/>"),
        ]:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    output = tmp_path / "out.jsonl.gz"
    counts = legi.extract(archive, output, ["travail", "commerce"])
    assert counts == {"travail": 1, "commerce": 0}
    rows = [json.loads(line) for line in gzip.open(output, "rt", encoding="utf-8")]
    assert rows[0]["code_key"] == "travail" and rows[0]["source_archive"] == "legi.tar.gz"
