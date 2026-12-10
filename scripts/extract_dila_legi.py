"""Extrait d'une archive LEGI de la DILA les articles de codes français choisis.

Lecture en flux de l'archive .tar.gz (rien n'est décompressé sur le disque) ;
écrit un fichier JSON Lines compressé, une ligne par version d'article.

    python scripts/extract_dila_legi.py ARCHIVE.tar.gz SORTIE.jsonl.gz [--codes travail commerce]

Données : fonds LEGI, DILA, Licence Ouverte 2.0 (réutilisation libre avec mention de la source).
"""

import argparse
import gzip
import hashlib
import json
import re
import sys
import tarfile
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from baobab.core.french_law import FRENCH_CODES, _clean  # noqa: E402

_FAR_FUTURE = "2999-01-01"


def _text(node, path: str) -> str | None:
    found = node.find(path)
    if found is None:
        return None
    return (found.text or "").strip() or None


def _inner_html(node) -> str:
    if node is None:
        return ""
    return (node.text or "") + "".join(ET.tostring(child, encoding="unicode") for child in node)


def _date(value: str | None) -> str | None:
    if not value or value.startswith("2999"):
        return None
    return value


def _section_path(root) -> str | None:
    titles = []
    tm = root.find("CONTEXTE/TEXTE/TM")
    while tm is not None:
        title = tm.find("TITRE_TM")
        if title is not None and (title.text or "").strip():
            titles.append(_clean(title.text))
        tm = tm.find("TM")
    return " > ".join(titles) or None


# Liens qui changent l'article ; les citations, concordances, etc. sont écartées.
MODIFYING_LINKS = {"cree", "modifie", "modification", "abroge", "transfere", "deplace"}


def _modifying_texts(root) -> list[dict]:
    """Textes qui ont créé, modifié ou abrogé l'article (liens « cible »)."""
    links = []
    for link in root.findall("LIENS/LIEN"):
        if link.get("sens") != "cible" or not (link.get("cidtexte") or "").startswith(("JORFTEXT", "LEGITEXT")):
            continue
        if (link.get("typelien") or "").lower() not in MODIFYING_LINKS:
            continue
        entry = {
            "type": (link.get("typelien") or "").lower(),
            "text_id": link.get("cidtexte"),
            "title": _clean(link.text),
            "date": link.get("datesignatexte") if (link.get("datesignatexte") or "").startswith(("1", "2")) else None,
        }
        if entry not in links:
            links.append(entry)
    return links


def parse_article(data: bytes, code_key: str, archive_name: str) -> dict | None:
    root = ET.fromstring(data)
    legiarti = _text(root, "META/META_COMMUN/ID")
    if not legiarti or not legiarti.startswith("LEGIARTI"):
        return None
    content = _clean(_inner_html(root.find("BLOC_TEXTUEL/CONTENU")))
    if not content:
        return None
    meta = root.find("META/META_SPEC/META_ARTICLE")
    return {
        "legiarti_id": legiarti,
        "code_key": code_key,
        "legitext_id": FRENCH_CODES[code_key]["id"],
        "num": _text(meta, "NUM") if meta is not None else None,
        "status": (_text(meta, "ETAT") if meta is not None else None) or "INCONNU",
        "valid_from": _date(_text(meta, "DATE_DEBUT")) if meta is not None else None,
        "valid_until": _date(_text(meta, "DATE_FIN")) if meta is not None else None,
        "section_path": _section_path(root),
        "content": content,
        "nota": _clean(_inner_html(root.find("NOTA/CONTENU"))) or None,
        "modified_by": _modifying_texts(root),
        "content_sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
        "source_archive": archive_name,
    }


def extract(archive: Path, output: Path, code_keys: list[str]) -> dict[str, int]:
    wanted = {FRENCH_CODES[key]["id"]: key for key in code_keys}
    pattern = re.compile(r"/(LEGITEXT\d{12})/article/.+/(LEGIARTI\d{12})\.xml$")
    counts = {key: 0 for key in code_keys}
    seen = 0
    with tarfile.open(archive, mode="r|gz") as tar, gzip.open(output, "wt", encoding="utf-8") as out:
        for member in tar:
            seen += 1
            # En lecture de flux, tarfile garde chaque entrée lue dans tar.members :
            # sur des millions de fichiers, la mémoire grossit sans fin. On vide la liste.
            tar.members = []
            if seen % 500_000 == 0:
                print(f"  {seen:,} entrées lues, {sum(counts.values()):,} articles retenus", flush=True)
            if not member.isfile():
                continue
            match = pattern.search(member.name)
            if not match or match.group(1) not in wanted:
                continue
            handle = tar.extractfile(member)
            if handle is None:
                continue
            code_key = wanted[match.group(1)]
            row = parse_article(handle.read(), code_key, archive.name)
            if row:
                out.write(json.dumps(row, ensure_ascii=False) + "\n")
                counts[code_key] += 1
    return counts


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--codes", nargs="+", default=["travail", "commerce"], choices=sorted(FRENCH_CODES))
    args = parser.parse_args()
    counts = extract(args.archive, args.output, args.codes)
    for key, count in counts.items():
        print(f"{FRENCH_CODES[key]['titre']} : {count:,} versions d'articles")


if __name__ == "__main__":
    main()
