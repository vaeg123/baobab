"""Extrait des archives de jurisprudence de la DILA un index léger des décisions de principe.

Cour de cassation (fonds CASS) : arrêts publiés au Bulletin seulement ; Conseil constitutionnel
(fonds CONSTIT) : toutes les décisions. Pour chaque décision : référence, date, formation,
solution, titrage et sommaire, textes cités ; pas le texte intégral (lu sur Judilibre ou
Légifrance à la demande), pour tenir dans la base Neon.

    python scripts/extract_dila_juri.py ARCHIVE.tar.gz SORTIE.jsonl.gz

Lecture en flux (rien n'est décompressé sur le disque). Données : DILA, Licence Ouverte 2.0.
"""

import argparse
import gzip
import json
import re
import sys
import tarfile
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from baobab.core.french_law import _clean  # noqa: E402

# Formation DILA → clé de chambre Judilibre (mêmes libellés que dans Baobab).
FORMATIONS = {
    "CHAMBRE_SOCIALE": "soc", "CHAMBRE_CIVILE_1": "civ1", "CHAMBRE_CIVILE_2": "civ2",
    "CHAMBRE_CIVILE_3": "civ3", "CHAMBRE_COMMERCIALE": "comm", "CHAMBRE_CRIMINELLE": "cr",
    "CHAMBRE_MIXTE": "mi", "ASSEMBLEE_PLENIERE": "pl", "CHAMBRES_REUNIES": "creun",
}


def _text(node, path: str) -> str | None:
    found = node.find(path)
    if found is None:
        return None
    return _clean("".join(found.itertext())) or None


def pourvoi(raw: str) -> str:
    """« 96-14258 » → « 96-14.258 » (forme de Judilibre)."""
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) == 7:
        return f"{digits[:2]}-{digits[2:4]}.{digits[4:]}"
    return (raw or "").strip()


def _summary(root) -> tuple[str | None, str | None]:
    titrages = [_clean("".join(s.itertext())) for s in root.findall("TEXTE/SOMMAIRE/SCT") if s.get("TYPE") == "PRINCIPAL"]
    sommaires = [_clean("".join(a.itertext())) for a in root.findall("TEXTE/SOMMAIRE/ANA")]
    return (" | ".join(t for t in titrages if t) or None), ("\n".join(s for s in sommaires if s) or None)


def _cited(root) -> list[str]:
    cited = []
    for link in root.findall("LIENS/LIEN"):
        label = _clean(link.text or "")
        if label and len(label) > 4 and label not in cited:
            cited.append(label[:200])
    return cited[:20]


def parse_cass(data: bytes) -> dict | None:
    root = ET.fromstring(data)
    bulletin = root.find("META/META_SPEC/META_JURI_JUDI/PUBLI_BULL")
    if bulletin is None or bulletin.get("publie") != "oui":
        return None
    numbers = [pourvoi(n.text) for n in root.findall("META/META_SPEC/META_JURI_JUDI/NUMEROS_AFFAIRES/NUMERO_AFFAIRE") if n.text]
    titrage, sommaire = _summary(root)
    formation = _text(root, "META/META_SPEC/META_JURI_JUDI/FORMATION") or ""
    return {
        "decision_id": _text(root, "META/META_COMMUN/ID"),
        "jurisdiction": "cc",
        "chamber": FORMATIONS.get(formation),
        "numbers": numbers,
        "decision_date": _text(root, "META/META_SPEC/META_JURI/DATE_DEC"),
        "title": _text(root, "META/META_SPEC/META_JURI/TITRE"),
        "solution": (_text(root, "META/META_SPEC/META_JURI/SOLUTION") or "").rstrip(" .") or None,
        "bulletin": _clean(bulletin.text or "") or None,
        "titrage": titrage,
        "sommaire": sommaire,
        "cited": _cited(root),
        "ecli": None,
    }


def parse_constit(data: bytes) -> dict | None:
    root = ET.fromstring(data)
    decision_id = _text(root, "META/META_COMMUN/ID")
    if not decision_id:
        return None
    titrage, sommaire = _summary(root)
    content = _text(root, "TEXTE/BLOC_TEXTUEL/CONTENU") or ""
    return {
        "decision_id": decision_id,
        "jurisdiction": "constit",
        "chamber": None,
        "numbers": [n for n in [_text(root, "META/META_SPEC/META_JURI/NUMERO")] if n],
        "decision_date": _text(root, "META/META_SPEC/META_JURI/DATE_DEC"),
        "title": _text(root, "META/META_SPEC/META_JURI/TITRE"),
        "solution": (_text(root, "META/META_SPEC/META_JURI/SOLUTION") or "").rstrip(" .") or None,
        "bulletin": None,
        "titrage": titrage or _text(root, "META/META_SPEC/META_JURI_CONSTIT/TITRE_JO"),
        # sans sommaire : le début de la décision (visas et considérants principaux)
        "sommaire": sommaire or (content[:1500] or None),
        "cited": _cited(root),
        "ecli": _text(root, "META/META_SPEC/META_JURI_CONSTIT/ECLI"),
    }


def extract(archive: Path, output: Path) -> dict[str, int]:
    parser = parse_constit if "constit" in archive.name.lower() else parse_cass
    counts = {"lus": 0, "retenus": 0}
    with tarfile.open(archive, mode="r|gz") as tar, gzip.open(output, "wt", encoding="utf-8") as out:
        for member in tar:
            tar.members = []  # lecture en flux : sinon la mémoire grossit sans fin
            if not member.isfile() or not member.name.endswith(".xml") or "/TEXT/" not in member.name:
                continue
            counts["lus"] += 1
            handle = tar.extractfile(member)
            if handle is None:
                continue
            try:
                row = parser(handle.read())
            except ET.ParseError:
                continue
            if row and row["decision_id"] and row["decision_date"]:
                out.write(json.dumps(row, ensure_ascii=False) + "\n")
                counts["retenus"] += 1
    return counts


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    counts = extract(args.archive, args.output)
    print(f"{counts['lus']:,} décisions lues, {counts['retenus']:,} retenues")


if __name__ == "__main__":
    main()
