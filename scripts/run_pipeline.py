"""
run_pipeline.py — Orchestrateur : tout se rafraîchit en une commande.

Étapes, et ce qui arrête le pipeline :
    1. Extraction des objets Salesforce      BLOQUANTE
    2. Chargement en staging                 BLOQUANTE
    3. Création des index                     avertissement
    4. Création des vues métier               avertissement
    5. Réconciliation source / cible         BLOQUANTE (sautée sans extraction)
    6. Contrôles qualité                      continue
    7. Listes de nettoyage                    avertissement
    8. Modèle en étoile

Distinction à bien tenir : une ALERTE qualité n'est PAS une erreur
technique. Le pipeline doit finir en succès même avec plusieurs règles en
alerte — il n'échoue que s'il n'a pas réussi à faire son travail.

En revanche, une règle NON ÉVALUÉE n'alimente PAS l'historique : un point
de courbe amputé ferait apparaître une amélioration qui n'a pas eu lieu, et
rien ne permettrait de le détecter après coup. Voir l'étape 6.

LECTURE SEULE côté Salesforce : extraction et comptages uniquement.
Aucune écriture. Les modifications passent par Data Loader, manuellement.

Lancement :
    python scripts/run_pipeline.py
    python scripts/run_pipeline.py --sans-extraction
    python scripts/run_pipeline.py --depuis 5
    python scripts/run_pipeline.py --sans-historique
    python scripts/run_pipeline.py --test-idempotence
    python scripts/run_pipeline.py --fictif      (données fictives, sans Salesforce)
"""

import argparse
import logging
import os
import sqlite3
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import pandas as pd

import config

RACINE = Path(__file__).resolve().parent.parent
DOSSIER_LOGS = RACINE / "logs"
DOSSIER_LOGS.mkdir(exist_ok=True)

HORODATAGE = datetime.now()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(message)s",
    datefmt="%H:%M:%S",
    handlers=[
        logging.FileHandler(
            DOSSIER_LOGS / f"pipeline_{HORODATAGE:%Y%m%d_%H%M}.log",
            encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
log = logging.getLogger("pipeline")

# ⚠️ Ne JAMAIS journaliser le contenu d'une ligne : seulement des volumes
# et des identifiants techniques. logs/ reste dans .gitignore, et un log
# n'est jamais collé dans un prompt IA sans avoir été relu.


class EchecBloquant(Exception):
    pass


def etape(numero, nom, fonction, bloquante=True):
    debut = time.time()
    log.info(f"▶ [{numero}] {nom}")
    try:
        resultat = fonction()
        log.info(f"✔ [{numero}] {nom} — {time.time() - debut:.1f} s")
        return resultat
    except Exception as e:
        duree = time.time() - debut
        if bloquante:
            log.error(f"✖ [{numero}] {nom} — ÉCHEC après {duree:.1f} s : {e}")
            raise EchecBloquant(nom) from e
        log.warning(f"⚠ [{numero}] {nom} — ignorée après {duree:.1f} s : {e}")
        return None


def empreinte(conn):
    """Lignes ET colonnes par table — base du test d'idempotence.

    Les colonnes comptent autant que les lignes : un chargement qui perdrait
    un champ garderait exactement le même nombre de lignes, et un test fondé
    sur les seuls effectifs le déclarerait idempotent."""
    tables = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name LIKE 'staging_%' ORDER BY name")]
    emp = {}
    for t in tables:
        lignes = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        colonnes = len(conn.execute(f"PRAGMA table_info({t})").fetchall())
        emp[t] = (lignes, colonnes)
    return emp


# ═══════════════════════════════════════════════════════════════════════

def source_extraction(fictif):
    """(connexion, extraire_tout) : Salesforce, ou le générateur fictif."""
    if fictif:
        from fictif.generer_extraction import extraire_tout
        return (lambda: None), extraire_tout
    from extract_salesforce import extraire_tout
    from salesforce_connexion import connexion
    return connexion, extraire_tout


def executer_pipeline(conn, depuis=1, sans_listes=False, historiser_qualite=True,
                      fictif=False):
    import creer_vues
    import quality_checks
    import verifier_chargement
    from load import charger, creer_index
    connexion, extraire_tout = source_extraction(fictif)

    sf = None
    donnees = None
    extraction_faite = False

    # ── 1. Extraction
    if depuis <= 1:
        def _connecter_et_extraire():
            nonlocal sf
            sf = connexion()
            d = extraire_tout(sf)
            if not d:
                raise RuntimeError("aucun objet extrait")
            total = sum(len(df) for df in d.values())
            log.info(f"    {len(d)} objets, {total} lignes au total")
            return d
        donnees = etape(1, "Extraction " + ("FICTIVE" if fictif else "Salesforce"),
                        _connecter_et_extraire,
                        bloquante=True)
        extraction_faite = True
    else:
        log.info("▶ [1] Extraction — ignorée (--sans-extraction)")

    # ── 2. Chargement
    if depuis <= 2 and donnees:
        etape(2, "Chargement en staging",
              lambda: charger(donnees, conn), bloquante=True)
    else:
        log.info("▶ [2] Chargement — ignoré (pas de données extraites)")

    # ── 3. Index
    # if_exists="replace" détruit les index : ils sont recréés après chaque
    # chargement, sinon certaines requêtes passent de secondes à minutes.
    if depuis <= 3:
        etape(3, "Création des index", lambda: creer_index(conn),
              bloquante=False)

    # ── 4. Vues métier
    # Même fragilité que les index face au DROP TABLE du chargement.
    #
    # creer_vues.creer() délègue le chargement à quality_checks, qui est
    # propriétaire de FICHIERS_VUES, puis interroge chaque vue créée. Il
    # renvoie False si l'une est inutilisable — on échoue alors l'étape au
    # lieu de le découvrir plus tard sous forme de règle NON ÉVALUÉE, noyée
    # dans un log de soixante lignes.
    if depuis <= 4:
        def _vues():
            if not creer_vues.creer(conn, verbeux=False):
                raise RuntimeError("au moins une vue est absente ou "
                                   "inutilisable — voir les lignes ✖ ci-dessus")
            log.info(f"    {len(quality_checks.REGLES)} vues de règles "
                     f"présentes et interrogeables")
            return True
        etape(4, "Création des vues métier", _vues, bloquante=False)

    # ── 5. Réconciliation
    # Un écart de volume invalide tout ce qui suit : bloquante.
    #
    # Mais seulement si une extraction a eu lieu. Sans extraction, elle
    # comparerait Salesforce AUJOURD'HUI au chargement d'hier : le moindre
    # enregistrement créé entre-temps ferait échouer une étape bloquante
    # pour une raison qui n'est pas une erreur.
    if depuis <= 5:
        if not extraction_faite:
            log.info("▶ [5] Réconciliation — sautée : sans extraction, elle "
                     "comparerait Salesforce maintenant à un chargement "
                     "antérieur")
        else:
            def _reconcilier():
                nonlocal sf
                # ── Contrôle BLOQUANT : le chargement est-il fidèle à
                # l'extraction ? Comparaison purement locale, donc exacte.
                # C'est la seule question dont la réponse invalide tout ce
                # qui suit.
                tables = {r[0] for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")}
                ecarts = []
                for objet, df_obj in (donnees or {}).items():
                    table = "staging_" + objet.replace("__c", "").lower()
                    if table not in tables:
                        log.warning(f"    {objet} : table {table} absente")
                        continue
                    n = conn.execute(
                        f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                    if n != len(df_obj):
                        ecarts.append((objet, len(df_obj), n))
                if ecarts:
                    for objet, extrait, charge in ecarts:
                        log.error(f"    {objet} : {extrait} extraites, "
                                  f"{charge} chargées")
                    raise RuntimeError(
                        "le chargement n'est pas fidèle à l'extraction")
                log.info(f"    {len(donnees)} objets : chargement fidèle à "
                         f"l'extraction, ligne pour ligne")

                if fictif:
                    return None
                # ── Contrôle INFORMATIF : Salesforce a-t-il bougé depuis ?
                # Non bloquant PAR CONSTRUCTION. L'extraction dure plus
                # d'une minute ; tout enregistrement créé pendant ce temps
                # produit un écart qui n'est pas une erreur. Le 15.10, un
                # contrat créé en cours d'extraction a fait échouer une
                # étape bloquante alors que les données étaient justes.
                # Un écart en sens inverse — plus de lignes en base qu'à la
                # source — reste anormal et est signalé comme tel.
                if sf is None:
                    sf = connexion()
                _, df = verifier_chargement.verifier(sf, conn, verbeux=False)
                bouge = 0
                for _, r in df.iterrows():
                    if r["erreur"]:
                        log.warning(f"    {r['objet']} : {r['erreur'][:60]}")
                    elif r["ecart"] > 0:
                        bouge += 1
                        log.info(f"    {r['objet']} : +{r['ecart']} créé(s) "
                                 f"dans Salesforce depuis l'extraction")
                    elif r["ecart"] < 0:
                        log.warning(
                            f"    {r['objet']} : {r['ecart']} — plus de "
                            f"lignes en base qu'à la source. Suppressions "
                            f"dans Salesforce, ou doublons au chargement ?")
                if not bouge:
                    log.info("    source inchangée depuis l'extraction")
                return df
            etape(5, "Réconciliation source / cible", _reconcilier,
                  bloquante=True)

    # ── 6. Contrôles qualité
    # Une alerte est un RÉSULTAT, pas une panne : l'étape continue.
    if depuis <= 6:
        def _qualite():
            synthese, details = quality_checks.executer(conn)
            if synthese.empty:
                raise RuntimeError("aucune règle exécutée")
            couv = quality_checks.couverture(conn)
            chemin = quality_checks.ecrire_excel(
                synthese, details, couv, HORODATAGE)

            for _, r in synthese.iterrows():
                if r["Verdict"] == "ALERTE":
                    log.info(f"    ALERTE      {r['Règle']} "
                             f"{int(r['Anomalies']):>7} — {r['Libellé']}")
                elif r["Verdict"] == "NON ÉVALUÉE":
                    log.warning(f"    NON ÉVALUÉE {r['Règle']} — "
                                f"{r['Commentaire']}")

            alertes = int((synthese["Verdict"] == "ALERTE").sum())
            bloq = int(((synthese["Verdict"] == "ALERTE") &
                        (synthese["Criticité"] == "BLOQUANT")).sum())
            non_eval = int((synthese["Verdict"] == "NON ÉVALUÉE").sum())
            log.info(f"    {alertes} alerte(s), dont {bloq} bloquante(s) ; "
                     f"{non_eval} non évaluée(s)")
            log.info(f"    rapport : {chemin}")

            # Historisation : même garde-fou que quality_checks.main().
            # Le pipeline appelle historiser() directement, donc il doit
            # refaire le contrôle lui-même : sans ça, une étape 4 en
            # avertissement produirait treize règles NON ÉVALUÉE, un point
            # de courbe à zéro anomalie, et une fausse amélioration
            # indétectable une fois dans la table.
            if not historiser_qualite:
                log.info("    historique : rien écrit (--sans-historique)")
            elif non_eval:
                log.warning(
                    f"    historique : RIEN ÉCRIT — {non_eval} règle(s) non "
                    "évaluée(s). Un point incomplet ferait apparaître une "
                    "amélioration qui n'a pas eu lieu. Corrigez les vues, "
                    "puis relancez avec --depuis 4.")
            else:
                quality_checks.historiser(synthese, conn, HORODATAGE)
                log.info("    historique : point ajouté à fait_qualite")
                if fictif:
                    from fictif.generer_historique import completer
                    n = completer(conn, synthese, HORODATAGE)
                    log.info(f"    historique : {n} points antérieurs SIMULÉS (base fictive)")

            return synthese
        etape(6, "Contrôles qualité", _qualite, bloquante=False)

    # ── 7. Listes de nettoyage
    # clean_list.py est un script plat : appelé en sous-processus plutôt
    # que refactoré, pour ne pas toucher à ce qui fonctionne.
    if depuis <= 7 and not sans_listes:
        def _listes():
            # Encodage sous Windows : la console et les tubes sont en cp1252.
            # Deux pannes en découlent, et elles se sont produites toutes
            # les deux le 14.10 — l'enfant n'a pas pu ENCODER « ✓ » vers un
            # tube cp1252, et le parent n'a pas pu DÉCODER « é » en UTF-8.
            # PYTHONUTF8 force le mode UTF-8 dans le processus fils ;
            # errors="replace" évite qu'un caractère isolé fasse tomber
            # l'étape une fois de plus.
            env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
            r = subprocess.run(
                [sys.executable, str(RACINE / "scripts" / "clean_list.py")],
                cwd=RACINE, capture_output=True, text=True,
                encoding="utf-8", errors="replace", env=env)
            if r.returncode != 0:
                for ligne in (r.stdout or "").splitlines():
                    if "✖" in ligne or "≠" in ligne:
                        log.error(f"    {ligne.strip()}")
                raise RuntimeError((r.stderr or "").strip()[-300:]
                                   or "classeur NON écrit — une liste "
                                      "contredit sa règle, voir ci-dessus")
            for ligne in (r.stdout or "").splitlines():
                if "lignes" in ligne or "✔" in ligne:
                    log.info(f"    {ligne.strip()}")
            return True
        etape(7, "Listes de nettoyage", _listes, bloquante=False)

    # ── 8. Modèle en étoile — reconstruit à chaque run, contrôlé avant écriture
    if depuis <= 8:
        def _etoile():
            import build_etoile
            r = build_etoile.construire(conn)
            for t, n in r["tables"].items():
                log.info(f"    {t:<16} {n:>7} lignes")
            log.info(f"    compagnie par source : {r['source_compagnie']}")
            t = r["taches"]
            log.info(f"    tâches ouvertes {t['ouvertes']}, en retard "
                     f"{t['en_retard']}, non classées {t['non_classees']}")
            log.info(f"    candidates à clore {t['a_clore']} ; marqueurs 2090+ gardés {t['marqueurs']}")
            e = r["equipement"]
            log.info(f"    équipement : {e['equipes']} clients équipés, "
                     f"{e['familles_moyennes']} famille(s) en moyenne ; "
                     f"{e['mono_police']} mono-police (I5)")
            log.info(f"    tranches {e['tranches']}")
            log.info(f"    segments {e['segments']}")
            if e["produits_a_qualifier"]:
                log.info(f"    produits à qualifier : {e['produits_a_qualifier']}")
            return r
        etape(8, "Modèle en étoile", _etoile, bloquante=False)      


def test_idempotence(conn, fois=3, fictif=False):
    """Extrait une fois, charge trois fois, compare les volumes.

    C'est le vrai test : if_exists="replace" garantit l'idempotence en
    théorie, mais il faut le prouver, pas le supposer.

    L'historique qualité n'est PAS alimenté pendant le test : trois runs
    de vérification fausseraient la courbe d'évolution, qui est la preuve
    chiffrée du travail accompli.
    """
    import creer_vues
    from load import charger, creer_index
    connexion, extraire_tout = source_extraction(fictif)

    log.info(f"Test d'idempotence — {fois} chargements consécutifs")
    sf = connexion()
    donnees = extraire_tout(sf)

    empreintes = []
    for i in range(1, fois + 1):
        log.info(f"▶ Passe {i}/{fois}")
        charger(donnees, conn)
        creer_index(conn)
        creer_vues.creer(conn, verbeux=False)
        e = empreinte(conn)
        empreintes.append(e)
        lignes = sum(n for n, _ in e.values())
        log.info(f"    {len(e)} tables, {lignes} lignes au total")

    reference = empreintes[0]
    ecarts = []
    for i, e in enumerate(empreintes[1:], start=2):
        for table in sorted(set(reference) | set(e)):
            avant, apres = reference.get(table), e.get(table)
            if avant != apres:
                ecarts.append((table, i, avant, apres))

    if ecarts:
        log.error("✖ Idempotence NON vérifiée :")
        for table, passe, avant, apres in ecarts:
            def _fmt(v):
                return "table absente" if v is None else \
                       f"{v[0]} lignes / {v[1]} colonnes"
            log.error(f"    {table} — passe 1 : {_fmt(avant)}, "
                      f"passe {passe} : {_fmt(apres)}")
        return False

    log.info(f"✔ Idempotence vérifiée : volumes et schémas identiques sur "
             f"{fois} passes")
    return True


# ═══════════════════════════════════════════════════════════════════════

def main():
    ap = argparse.ArgumentParser(
        description="Pipeline Salesforce → SQLite → contrôles qualité")
    ap.add_argument("--depuis", type=int, default=1, metavar="N",
                    help="reprendre à l'étape N (1 à 7)")
    ap.add_argument("--sans-extraction", action="store_true",
                    help="équivalent à --depuis 3, travaille sur la base "
                         "existante — la réconciliation est alors sautée")
    ap.add_argument("--sans-listes", action="store_true",
                    help="ne pas régénérer les listes de nettoyage")
    ap.add_argument("--sans-historique", action="store_true",
                    help="ne rien écrire dans fait_qualite — pour un run de "
                         "vérification qui ne doit pas peser sur la courbe")
    ap.add_argument("--test-idempotence", action="store_true",
                    help="extrait une fois, charge trois fois, compare")
    ap.add_argument("--fictif", action="store_true",
                    help="remplace Salesforce par une base générée, 100 %% fictive")
    args = ap.parse_args()

    depuis = 3 if args.sans_extraction else args.depuis
    conn = sqlite3.connect(RACINE / config.DB)
    code = 0

    log.info("=" * 68)
    log.info(f"Pipeline — {HORODATAGE:%d.%m.%Y %H:%M}")
    log.info("=" * 68)

    try:
        if args.test_idempotence:
            code = 0 if test_idempotence(conn, fictif=args.fictif) else 1
        else:
            executer_pipeline(conn, depuis=depuis,
                              sans_listes=args.sans_listes,
                              historiser_qualite=not args.sans_historique,
                              fictif=args.fictif)
            log.info("=" * 68)
            log.info("Pipeline terminé")
    except EchecBloquant as e:
        log.error("=" * 68)
        log.error(f"Pipeline INTERROMPU à l'étape bloquante : {e}")
        log.error("La base est laissée en l'état. Corrigez, puis relancez "
                  "avec --depuis N pour reprendre sans tout refaire.")
        code = 1
    except KeyboardInterrupt:
        log.warning("Interrompu manuellement")
        code = 130
    finally:
        conn.close()

    return code


if __name__ == "__main__":
    sys.exit(main())