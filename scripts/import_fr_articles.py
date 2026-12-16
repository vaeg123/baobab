"""Import des articles de codes français (fonds LEGI de la DILA) dans la base BAOBAB.

À lancer par l'administrateur : l'adresse de la base est lue dans le presse-papiers
(copiée depuis Vercel, DATABASE_URL), jamais affichée ni enregistrée.

    python scripts/import_fr_articles.py verifier
        Lecture seule : taille de la base et des plus grosses tables.
    python scripts/import_fr_articles.py importer FICHIER.jsonl.gz
        Crée la table legal_fr_articles si besoin (migration 022) puis insère ou met
        à jour les articles. Peut être relancé sans créer de doublons.
    python scripts/import_fr_articles.py jurisprudence FICHIER.jsonl.gz [--depuis AAAA-MM-JJ]
        Crée la table legal_fr_decisions si besoin (migration 023) puis insère ou met à jour
        l'index de jurisprudence produit par extract_dila_juri.py.
    python scripts/import_fr_articles.py tester
        Lecture seule : exécute sur la base les fonctions de Baobab qui lisent l'index
        de jurisprudence (numéro de pourvoi, recherche par mots, Conseil constitutionnel).
    python scripts/import_fr_articles.py reservoir
        Essaie le réservoir de connexions (baobab/db_pool.py) sur la vraie base, sans rien écrire :
        durée d'une connexion neuve et d'une connexion réutilisée, reprise après une connexion
        coupée par le serveur. Adresse lue dans le presse-papiers, comme « tester ».

    python scripts/import_fr_articles.py migrer-026 [--oui]
        Enregistre le texte indexé des arrêts dans une colonne (migration 026), après avoir mesuré
        la recherche par mots de l'analyse ; la mesure est refaite ensuite pour comparer.

    python scripts/import_fr_articles.py dossiers [--oui]
        Crée les tables de l'historique des analyses et des dossiers clients (migration 025),
        puis exécute les requêtes de Baobab sur un espace de vérification qui est ensuite effacé.
"""

import asyncio
import getpass
import gzip
import json
import sys
from datetime import date
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import asyncpg

ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "baobab" / "db" / "migrations" / "022_french_code_articles.sql"
NUM_MIGRATION = ROOT / "baobab" / "db" / "migrations" / "024_french_article_num_length.sql"
COLUMNS = ["legiarti_id", "code_key", "legitext_id", "num", "status", "valid_from", "valid_until",
           "section_path", "content", "nota", "modified_by", "content_sha256", "source_archive"]
BATCH = 2000
DECISIONS_MIGRATION = ROOT / "baobab" / "db" / "migrations" / "023_french_decisions_index.sql"
DECISION_COLUMNS = ["decision_id", "jurisdiction", "chamber", "numbers", "decision_date", "title", "solution",
                    "bulletin", "titrage", "sommaire", "cited", "ecli", "source_archive"]


def normalize(url: str) -> str:
    url = url.strip().replace("postgresql+asyncpg://", "postgresql://")
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != "channel_binding"]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def read_clipboard() -> str:
    """Lit le presse-papiers puis le vide, pour ne pas y laisser l'adresse de la base."""
    try:
        import tkinter
        root = tkinter.Tk()
        root.withdraw()
        try:
            value = root.clipboard_get()
        except tkinter.TclError:
            value = ""
        root.clipboard_clear()
        root.update()
        root.destroy()
        return value or ""
    except Exception:
        return ""


INTERACTIVE = sys.stdin is not None and sys.stdin.isatty() and "--oui" not in sys.argv


def ask(prompt: str) -> str | None:
    """Saisie au clavier ; None si le terminal n'en transmet pas (commande « ! » de Claude Code)."""
    global INTERACTIVE
    if not INTERACTIVE:
        return None
    try:
        return input(prompt)
    except EOFError:
        INTERACTIVE = False
        print()
        return None


def confirm(question: str) -> bool:
    """Confirmation avant écriture : saisie « oui », ou option --oui quand le terminal
    n'accepte pas de saisie (commande lancée depuis Claude Code avec « ! »)."""
    if "--oui" in sys.argv:
        print(question + " oui (option --oui)")
        return True
    if not INTERACTIVE:
        print(question + " → relancez avec l'option --oui pour confirmer.")
        return False
    answer = ask(question + " Tapez oui pour confirmer : ")
    if answer is None:
        print("→ saisie impossible dans ce terminal : relancez avec l'option --oui pour confirmer.")
        return False
    return answer.strip().lower() in {"oui", "o"}


async def connect() -> asyncpg.Connection:
    if INTERACTIVE:
        print("1. Sur Vercel (projet baobab, Settings > Environment Variables), copiez la valeur de DATABASE_URL.")
        ask("2. Revenez ici et appuyez sur Entrée (inutile de coller) : ")
    if not INTERACTIVE:
        print("Adresse de la base lue dans le presse-papiers (copiez DATABASE_URL depuis Vercel avant de lancer).")
    url = read_clipboard()
    if not url.strip().startswith(("postgres://", "postgresql://", "postgresql+asyncpg://")) and not INTERACTIVE:
        sys.exit("Le presse-papiers ne contient pas une adresse de base PostgreSQL : copiez DATABASE_URL depuis Vercel puis relancez.")
    if not url.strip().startswith(("postgres://", "postgresql://", "postgresql+asyncpg://")):
        print("\nLe presse-papiers ne contient pas une adresse de base PostgreSQL.")
        url = getpass.getpass("Collez-la par clic droit puis Entrée (rien ne s'affiche) : ")
    if not url.strip():
        sys.exit("Aucune adresse saisie. Arrêt.")
    try:
        return await asyncpg.connect(normalize(url), statement_cache_size=0, timeout=20)
    except Exception as exc:  # message sans l'adresse
        sys.exit(f"Connexion impossible ({exc.__class__.__name__}). Vérifiez la valeur copiée.")


async def report(conn: asyncpg.Connection) -> None:
    size = await conn.fetchval("SELECT pg_size_pretty(pg_database_size(current_database()))")
    print(f"\nTaille de la base : {size}")
    rows = await conn.fetch("""
        SELECT c.relname AS table_name, pg_size_pretty(pg_total_relation_size(c.oid)) AS total,
               c.reltuples::bigint AS lignes
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE c.relkind = 'r' AND n.nspname = 'public'
        ORDER BY pg_total_relation_size(c.oid) DESC LIMIT 12""")
    for row in rows:
        print(f"  {row['table_name']:<40} {row['total']:>10}  ~{max(row['lignes'], 0):,} lignes")


def read_rows(path: Path):
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            for key in ("valid_from", "valid_until"):
                row[key] = date.fromisoformat(row[key]) if row.get(key) else None
            row["modified_by"] = json.dumps(row.get("modified_by") or [], ensure_ascii=False)
            yield tuple(row.get(column) for column in COLUMNS)


async def import_file(conn: asyncpg.Connection, path: Path) -> None:
    await report(conn)
    total = sum(1 for _ in gzip.open(path, "rt", encoding="utf-8"))
    print(f"\nFichier : {path.name}, {total:,} versions d'articles.")
    if not confirm("Créer la table si besoin et importer ?"):
        sys.exit("Import annulé, rien n'a été modifié.")
    async with conn.transaction():
        await conn.execute(MIGRATION.read_text(encoding="utf-8"))
        await conn.execute(NUM_MIGRATION.read_text(encoding="utf-8"))
    done = 0
    batch: list[tuple] = []
    rows = read_rows(path)
    while True:
        batch = [row for _, row in zip(range(BATCH), rows)]
        if not batch:
            break
        async with conn.transaction():
            await conn.execute("CREATE TEMP TABLE IF NOT EXISTS fr_import (LIKE legal_fr_articles INCLUDING DEFAULTS) ON COMMIT DELETE ROWS")
            await conn.copy_records_to_table("fr_import", records=batch, columns=COLUMNS)
            await conn.execute(f"""
                INSERT INTO legal_fr_articles ({", ".join(COLUMNS)})
                SELECT {", ".join(COLUMNS)} FROM fr_import
                ON CONFLICT (legiarti_id) DO UPDATE SET
                    {", ".join(f"{c} = EXCLUDED.{c}" for c in COLUMNS[1:])}, imported_at = NOW()
                WHERE legal_fr_articles.content_sha256 IS DISTINCT FROM EXCLUDED.content_sha256
                   OR legal_fr_articles.status IS DISTINCT FROM EXCLUDED.status
                   OR legal_fr_articles.valid_until IS DISTINCT FROM EXCLUDED.valid_until
                   OR legal_fr_articles.section_path IS DISTINCT FROM EXCLUDED.section_path
                   OR legal_fr_articles.modified_by IS DISTINCT FROM EXCLUDED.modified_by""")
        done += len(batch)
        print(f"  {done:,} / {total:,}", flush=True)
    counts = await conn.fetch("SELECT code_key, count(*) AS n, count(*) FILTER (WHERE status = 'VIGUEUR') AS v FROM legal_fr_articles GROUP BY 1 ORDER BY 1")
    print("\nImport terminé :")
    for row in counts:
        print(f"  {row['code_key']:<12} {row['n']:,} versions, dont {row['v']:,} en vigueur")
    await report(conn)


def read_decisions(path: Path, since: str | None):
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            if since and row["decision_date"] < since:
                continue
            row["decision_date"] = date.fromisoformat(row["decision_date"])
            row["cited"] = json.dumps(row.get("cited") or [], ensure_ascii=False)
            row["source_archive"] = path.name
            yield tuple(row.get(column) for column in DECISION_COLUMNS)


async def import_decisions(conn: asyncpg.Connection, path: Path, since: str | None) -> None:
    await report(conn)
    total = sum(1 for _ in read_decisions(path, since))
    print(f"\nFichier : {path.name}, {total:,} décisions" + (f" depuis le {since}" if since else "") + ".")
    if not confirm("Créer la table si besoin et importer ?"):
        sys.exit("Import annulé, rien n'a été modifié.")
    async with conn.transaction():
        await conn.execute(DECISIONS_MIGRATION.read_text(encoding="utf-8"))
    done = 0
    rows = read_decisions(path, since)
    while True:
        batch = [row for _, row in zip(range(BATCH), rows)]
        if not batch:
            break
        async with conn.transaction():
            await conn.execute("CREATE TEMP TABLE IF NOT EXISTS fr_dec_import (LIKE legal_fr_decisions INCLUDING DEFAULTS) ON COMMIT DELETE ROWS")
            await conn.copy_records_to_table("fr_dec_import", records=batch, columns=DECISION_COLUMNS)
            await conn.execute(f"""
                INSERT INTO legal_fr_decisions ({", ".join(DECISION_COLUMNS)})
                SELECT {", ".join(DECISION_COLUMNS)} FROM fr_dec_import
                ON CONFLICT (decision_id) DO UPDATE SET
                    {", ".join(f"{c} = EXCLUDED.{c}" for c in DECISION_COLUMNS[1:])}, imported_at = NOW()""")
        done += len(batch)
        print(f"  {done:,} / {total:,}", flush=True)
    counts = await conn.fetch("SELECT jurisdiction, count(*) AS n FROM legal_fr_decisions GROUP BY 1 ORDER BY 1")
    print("\nImport terminé :")
    for row in counts:
        print(f"  {row['jurisdiction']:<10} {row['n']:,} décisions")
    await report(conn)


async def test_index() -> None:
    """Fonctions de production (baobab.api.routes.legal_fr) exécutées sur la base réelle."""
    import os
    import time

    sys.path.insert(0, str(ROOT))
    import logging

    logging.basicConfig(level=logging.WARNING, format="     cause : %(message)s")
    from baobab.api.routes import legal, legal_fr

    legal.DATABASE_URL = os.environ["DATABASE_URL"]  # lue à l'import du module en production

    checks = [
        ("pourvoi 76-13.470", legal_fr._local_decision_by_number("76-13.470")),
        ("pourvoi 99-43.334", legal_fr._local_decision_by_number("99-43.334")),
        ("mots « vices cachés délai » (civ1)", legal_fr._local_decision_search("vices cachés délai", "civ1", 3)),
        ("mots « clause non-concurrence contrepartie financière »", legal_fr._local_decision_search("clause non-concurrence contrepartie financière", None, 3)),
        ("mots « vices cachés véhicule occasion garage compteur kilométrique »",
         legal_fr._local_decision_search("vices cachés véhicule occasion garage compteur kilométrique", None, 4)),
        ("Conseil constitutionnel « garde à vue »", legal_fr._local_decision_search("garde à vue", None, 2, jurisdiction="constit")),
    ]
    for label, call in checks:
        start = time.perf_counter()
        found = await call
        ms = round((time.perf_counter() - start) * 1000)
        if found is None:
            print(f"✗ {label} : ERREUR (requête refusée ou table absente)")
            continue
        print(f"✓ {label} : {len(found)} résultat(s), {ms} ms")
        for d in found[:3]:
            print(f"     {d['ref']} — {(d['text'] or '')[:90]}")
    del os.environ["DATABASE_URL"]


DOSSIERS_MIGRATION = ROOT / "baobab" / "db" / "migrations" / "025_legal_dossiers.sql"


async def setup_dossiers() -> None:
    """Migration 025 puis essai des requêtes réelles de Baobab sur un espace de vérification effacé ensuite."""
    import secrets

    sys.path.insert(0, str(ROOT))
    from baobab.core.dossiers import PostgresStore, all_deadlines

    url = read_clipboard()
    if not url.strip().startswith(("postgres://", "postgresql://", "postgresql+asyncpg://")):
        sys.exit("Le presse-papiers ne contient pas une adresse de base PostgreSQL : copiez DATABASE_URL depuis Vercel puis relancez.")
    dsn = normalize(url)
    conn = await asyncpg.connect(dsn, statement_cache_size=0, timeout=20)
    try:
        exists = await conn.fetchval("SELECT to_regclass('public.legal_saved_results') IS NOT NULL")
        if exists:
            print("Tables déjà présentes : migration 025 non rejouée.")
        elif confirm("Créer les tables legal_dossiers et legal_saved_results (migration 025) ?"):
            await conn.execute(DOSSIERS_MIGRATION.read_text(encoding="utf-8"))
            print("✓ migration 025 appliquée")
        else:
            return
    finally:
        await conn.close()

    ws = "verification-baobab-" + secrets.token_hex(4)
    store = PostgresStore(dsn)
    data = {"question": "Essai", "fiche": {"titre": "Essai de vérification", "vigilance": {"delais": [
        {"objet": "Délai d'essai", "echeance": "2030-01-01", "point_de_depart": "2028-01-01"}]}}}
    checks = []
    try:
        saved = await store.save_result(ws, "analyse", data)
        checks.append(("enregistrement", saved["titre"] == "Essai de vérification"))
        checks.append(("recherche par mots", len(await store.list_results(ws, "vérif")) == 1))
        checks.append(("recherche sans résultat", await store.list_results(ws, "bail%") == []))
        dossier = await store.create_dossier(ws, "Dossier d'essai", "REF-1", None)
        checks.append(("rangement", await store.file_result(ws, saved["result_id"], dossier["dossier_id"])))
        checks.append(("dossiers et comptage", (await store.list_dossiers(ws))[0]["nb_resultats"] == 1))
        checks.append(("mise à jour du dossier", (await store.update_dossier(ws, dossier["dossier_id"], {"notes": "n"}))["notes"] == "n"))
        checks.append(("échéances", [d["echeance"] for d in await all_deadlines(store, ws)] == ["2030-01-01"]))
        checks.append(("lecture complète", (await store.get_result(ws, saved["result_id"]))["data"]["question"] == "Essai"))
        checks.append(("cloisonnement", await store.get_result(ws + "-autre", saved["result_id"]) is None))
        checks.append(("suppression du dossier", await store.delete_dossier(ws, dossier["dossier_id"]) == 1))
        other = await store.save_result(ws, "analyse", data)
        checks.append(("suppression d'une analyse", await store.delete_result(ws, other["result_id"])))
    finally:
        conn = await asyncpg.connect(dsn, statement_cache_size=0, timeout=20)
        try:
            await conn.execute("DELETE FROM legal_saved_results WHERE workspace_id = $1", ws)
            await conn.execute("DELETE FROM legal_dossiers WHERE workspace_id = $1", ws)
        finally:
            await conn.close()
    for label, ok in checks:
        print(f"{'✓' if ok else '✗'} {label}")
    print("Espace de vérification effacé." + ("" if all(ok for _, ok in checks) else " Des contrôles ont échoué."))


SEARCH_COLUMN_MIGRATION = ROOT / "baobab" / "db" / "migrations" / "026_french_decisions_search_column.sql"


async def migrate_026() -> None:
    """Migration 026 encadrée par la mesure de la recherche par mots de l'analyse (lecture seule)."""
    import time

    url = read_clipboard()
    if not url.strip().startswith(("postgres://", "postgresql://", "postgresql+asyncpg://")):
        sys.exit("Le presse-papiers ne contient pas une adresse de base PostgreSQL : copiez DATABASE_URL depuis Vercel puis relancez.")
    conn = await asyncpg.connect(normalize(url), statement_cache_size=0, timeout=20)
    words = "voiture occasion moteur vice caché garantie conformité vendeur professionnel"
    query = ("SELECT count(*) FROM legal_fr_decisions d, "
             "to_tsquery('simple', replace(plainto_tsquery('french', $1)::text, ' & ', ' | ')) AS q "
             "WHERE {expr} @@ q AND d.jurisdiction = 'cc'")

    async def measure(expr: str, label: str) -> None:
        for attempt in (1, 2):  # la 2e mesure, données en mémoire, est la plus représentative
            started = time.monotonic()
            count = await conn.fetchval(query.format(expr=expr), words)
            print(f"  {label}, mesure {attempt} : {count} arrêts trouvés en {(time.monotonic() - started) * 1000:.0f} ms")

    try:
        total = await conn.fetchval("SELECT count(*) FROM legal_fr_decisions")
        print(f"Index local : {total} décisions.")
        await measure("french_decision_tsv(d.titrage, d.sommaire)", "Recherche actuelle (texte recalculé)")
        exists = await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
            "WHERE table_name = 'legal_fr_decisions' AND column_name = 'search_tsv')")
        if exists:
            print("Colonne search_tsv déjà présente : migration 026 non rejouée.")
        elif confirm(f"Ajouter la colonne search_tsv et son index à {total} décisions (migration 026) ?"):
            started = time.monotonic()
            await conn.execute(SEARCH_COLUMN_MIGRATION.read_text(encoding="utf-8"), timeout=600)
            print(f"✓ migration 026 appliquée en {time.monotonic() - started:.0f} s")
        else:
            return
        await measure("d.search_tsv", "Recherche avec la colonne")
        same = await conn.fetchval(
            "SELECT count(*) FROM legal_fr_decisions WHERE search_tsv IS DISTINCT FROM french_decision_tsv(titrage, sommaire)")
        print(("✓ " if same == 0 else "✗ ") + f"colonne identique au texte recalculé ({same} écart(s))")
    finally:
        await conn.close()


async def check_pool() -> None:
    """Réservoir de connexions sur la vraie base : lecture seule, aucune donnée modifiée."""
    import time

    sys.path.insert(0, str(ROOT))
    from baobab import db_pool

    url = read_clipboard()
    if not url.strip().startswith(("postgres://", "postgresql://", "postgresql+asyncpg://")):
        sys.exit("Le presse-papiers ne contient pas une adresse de base PostgreSQL : copiez DATABASE_URL depuis Vercel puis relancez.")
    dsn = normalize(url)
    checks = []

    async def timed(open_conn) -> float:
        started = time.monotonic()
        conn = await open_conn()
        try:
            assert await conn.fetchval("SELECT 1") == 1
        finally:
            await conn.close()
        return (time.monotonic() - started) * 1000

    direct = [await timed(lambda: asyncpg.connect(dsn, statement_cache_size=0, timeout=20)) for _ in range(3)]
    pooled = [await timed(lambda: db_pool.connect(dsn, statement_cache_size=0)) for _ in range(4)]
    print(f"Connexion neuve à chaque accès : {', '.join(f'{t:.0f}' for t in direct)} ms")
    print(f"Réservoir (1re puis réutilisées) : {', '.join(f'{t:.0f}' for t in pooled)} ms")
    checks.append(("connexion réutilisée plus rapide qu'une connexion neuve", max(pooled[1:]) < min(direct)))
    other = [await timed(lambda: db_pool.connect(dsn)) for _ in range(2)]
    checks.append(("réservoir avec cache de requêtes (comme la recherche)", len(other) == 2))

    # Connexion coupée côté serveur : la connexion du réservoir coupe sa propre connexion serveur
    # (avec le répartiteur de Neon, une autre connexion peut partager la même connexion serveur),
    # puis la requête suivante doit réussir sur une connexion valide.
    conn = await db_pool.connect(dsn, statement_cache_size=0)
    try:
        await conn.fetchval("SELECT pg_terminate_backend(pg_backend_pid())")
        cut = "aucune erreur visible"
    except Exception as exc:  # noqa: BLE001 - la coupure interrompt normalement la requête
        cut = exc.__class__.__name__
    finally:
        await conn.close()
    await asyncio.sleep(0.5)
    try:
        conn = await db_pool.connect(dsn, statement_cache_size=0)
        try:
            ok = await conn.fetchval("SELECT 1") == 1
        finally:
            await conn.close()
    except Exception as exc:  # noqa: BLE001 - le contrôle rapporte l'échec au lieu de s'arrêter
        print(f"  erreur après coupure : {exc.__class__.__name__}: {exc}")
        ok = False
    checks.append((f"reprise après connexion coupée (coupure : {cut})", ok))
    for pool in list(db_pool._POOLS.values()):  # noqa: SLF001
        await pool.close()
    for label, ok in checks:
        print(("✓ " if ok else "✗ ") + label)


async def main() -> None:
    for stream in (sys.stdout, sys.stderr):  # accents lisibles dans le terminal Windows
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    if len(sys.argv) < 2 or sys.argv[1] not in {"verifier", "importer", "jurisprudence", "tester", "dossiers", "reservoir", "migrer-026"}:
        sys.exit(__doc__)
    if sys.argv[1] in {"importer", "jurisprudence"} and (len(sys.argv) < 3 or not Path(sys.argv[2]).is_file()):
        sys.exit("Indiquez le fichier .jsonl.gz produit par extract_dila_legi.py ou extract_dila_juri.py.")
    since = sys.argv[sys.argv.index("--depuis") + 1] if "--depuis" in sys.argv else None
    print("=== BAOBAB — articles de codes français (DILA) ===\n")
    if sys.argv[1] == "tester":
        import os
        url = read_clipboard()
        if not url.strip().startswith(("postgres://", "postgresql://", "postgresql+asyncpg://")):
            sys.exit("Le presse-papiers ne contient pas une adresse de base PostgreSQL : copiez DATABASE_URL depuis Vercel puis relancez.")
        os.environ["DATABASE_URL"] = normalize(url)  # en mémoire du processus seulement
        await test_index()
        return
    if sys.argv[1] == "dossiers":
        await setup_dossiers()
        return
    if sys.argv[1] == "migrer-026":
        await migrate_026()
        return
    if sys.argv[1] == "reservoir":
        await check_pool()
        return
    conn = await connect()
    try:
        if sys.argv[1] == "verifier":
            await report(conn)
        elif sys.argv[1] == "jurisprudence":
            await import_decisions(conn, Path(sys.argv[2]), since)
        else:
            await import_file(conn, Path(sys.argv[2]))
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
